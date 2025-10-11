from fastapi import FastAPI, Request
import requests
import os
import json
import logging
from datetime import datetime, timedelta
from .functions.functions import get_recipe, display_shopping_list

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

if os.getenv("RENDER") is None:
    from dotenv import load_dotenv
    load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SPOONACULAR_KEY = os.getenv("SPOONACULAR_KEY")

# --- Check required environment variables ---
missing_keys = []
if not TELEGRAM_TOKEN:
    missing_keys.append("TELEGRAM_TOKEN")
if not SPOONACULAR_KEY:
    missing_keys.append("SPOONACULAR_KEY")

if missing_keys:
    logger.error(f"Missing required environment variables: {', '.join(missing_keys)}")
    raise RuntimeError(f"Cannot start app. Missing required environment variables: {', '.join(missing_keys)}")
else:
    logger.info("All required environment variables found ✅")


app = FastAPI()
STATE_FILE = "user_states.json"
STATE_TIMEOUT = timedelta(minutes=2)  # Reset state if inactive for 2 minutes
API_URL = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

# --- Helpers ---
def load_states():
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        logger.warning(f"{STATE_FILE} not found or invalid. Starting empty states.")
        return {}


def save_states(states):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(states, f)
    except Exception as e:
        logger.error(f"Failed to save states: {e}")


def send_message(chat_id, text, reply_markup=None, disable_web_preview=True):
    data = {
        "chat_id": chat_id, 
        "text": text, 
        "parse_mode": "Markdown",
        "disable_web_page_preview": disable_web_preview  # Keeps messages clean
    }
    if reply_markup:
        data["reply_markup"] = reply_markup
    try:
        resp = requests.post(f"{API_URL}/sendMessage", json=data)
        resp.raise_for_status()
        logger.info(f"Sent message to {chat_id}")
        return resp.json()  # Return response in case you need it
    except requests.RequestException as e:
        logger.error(f"Failed to send message to {chat_id}: {e}")
        return None


def reset_inactive_users(states):
    now = datetime.utcnow()
    for chat_id, info in list(states.items()):
        # Ensure info is a dict
        if isinstance(info, str):
            info = {"state": info, "last_time": None}

        last_time_str = info.get("last_time")
        if last_time_str:
            try:
                last_time = datetime.fromisoformat(last_time_str)
                if now - last_time > STATE_TIMEOUT:
                    logger.info(f"Resetting state for user {chat_id} due to inactivity")
                    states[chat_id] = {"state": "start", "last_time": None}
                else:
                    # Keep the existing info
                    states[chat_id] = info
            except Exception as e:
                logger.warning(f"Failed to parse last_time for user {chat_id}: {e}")
                states[chat_id] = {"state": "start", "last_time": None}
        else:
            states[chat_id] = info



# --- Webhook endpoint ---
@app.post("/message")
async def telegram_webhook(req: Request):
    try:
        update = await req.json()
    except json.JSONDecodeError:
        logger.error("Invalid JSON received in webhook")
        return {"ok": False, "error": "Invalid JSON"}

    states = load_states()
    reset_inactive_users(states)

    try:
        if "message" in update:
            chat_id = str(update["message"]["chat"]["id"])
            text = update["message"].get("text", "")
            user_info = states.get(chat_id, {"state": "start", "last_time": None})
            state = user_info.get("state", "start")

            if state == "start":
                send_message(
                    chat_id,
                    "Hey 👋 What do you want to do today?",
                    reply_markup={
                        "keyboard": [["🛒 Create Meal"], ["📂 View lists"]],
                        "one_time_keyboard": True,
                        "resize_keyboard": True,
                    },
                )
                states[chat_id] = {"state": "choose_option", "last_time": datetime.utcnow().isoformat()}

            elif state == "choose_option":
                if "Create" in text:
                    send_message(chat_id, "Great! 🍳 What meal do you have in mind? Eg. Spaghetti Bolognese.")
                    states[chat_id] = {"state": "waiting_for_meal", "last_time": datetime.utcnow().isoformat()}
                elif "View" in text:
                    send_message(chat_id, "📂 Feature coming soon!")
                    states[chat_id] = {"state": "start", "last_time": None}
                else:
                    send_message(chat_id, "Please choose one of the options 👇")

            elif state == "waiting_for_meal":
                meal = text
                try:
                    recipe_id = get_recipe(meal, SPOONACULAR_KEY)
                    message = display_shopping_list(recipe_id, SPOONACULAR_KEY)
                    send_message(chat_id, message)
                except Exception as e:
                    logger.error(f"Error fetching recipe/ingredients for '{meal}': {e}")
                    send_message(chat_id, "Oops! Something went wrong while fetching your recipe. Please try again later.")
                states[chat_id] = {"state": "start", "last_time": None}

        save_states(states)
    except Exception as e:
        logger.error(f"Unhandled error processing update: {e}")

    return {"ok": True}
