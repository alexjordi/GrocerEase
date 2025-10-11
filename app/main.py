from fastapi import FastAPI, Request
import requests
import os
import json
import logging
from .functions.functions import get_recipe, get_ingredients

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

# Only load dotenv locally (not in Render)
if os.getenv("RENDER") is None:
    from dotenv import load_dotenv
    load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SPOONACULAR_KEY = os.getenv("SPOONACULAR_KEY")
API_URL = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

app = FastAPI()
STATE_FILE = "user_states.json"


# --- Helpers ---
def load_states():
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except FileNotFoundError:
        logger.warning(f"{STATE_FILE} not found. Starting with empty states.")
        return {}
    except json.JSONDecodeError:
        logger.error(f"Failed to decode {STATE_FILE}. Starting with empty states.")
        return {}


def save_states(states):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(states, f)
    except Exception as e:
        logger.error(f"Failed to save states: {e}")


def send_message(chat_id, text, reply_markup=None):
    data = {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}
    if reply_markup:
        data["reply_markup"] = reply_markup
    try:
        resp = requests.post(f"{API_URL}/sendMessage", json=data)
        resp.raise_for_status()
        logger.info(f"Sent message to {chat_id}")
    except requests.RequestException as e:
        logger.error(f"Failed to send message to {chat_id}: {e}")


# --- Webhook endpoint ---
@app.post("/message")
async def telegram_webhook(req: Request):
    try:
        update = await req.json()
    except json.JSONDecodeError:
        logger.error("Invalid JSON received in webhook")
        return {"ok": False, "error": "Invalid JSON"}

    states = load_states()

    try:
        if "message" in update:
            chat_id = str(update["message"]["chat"]["id"])
            text = update["message"].get("text", "")
            state = states.get(chat_id, "start")

            if state == "start":
                send_message(
                    chat_id,
                    "Hey 👋 What do you want to do today?",
                    reply_markup={
                        "keyboard": [["🛒 Create list"], ["📂 View lists"]],
                        "one_time_keyboard": True,
                        "resize_keyboard": True,
                    },
                )
                states[chat_id] = "choose_option"

            elif state == "choose_option":
                if "Create" in text:
                    send_message(chat_id, "Great! 🍳 What meal do you have in mind?")
                    states[chat_id] = "waiting_for_meal"
                elif "View" in text:
                    send_message(chat_id, "📂 Feature coming soon!")
                    states[chat_id] = "start"
                else:
                    send_message(chat_id, "Please choose one of the options 👆")

            elif state == "waiting_for_meal":
                meal = text
                try:
                    recipe_id = get_recipe(meal, SPOONACULAR_KEY)
                    ingredients = get_ingredients(recipe_id, SPOONACULAR_KEY)
                    ingredients.sort()
                    formatted_items = "\n".join([f"• {item}" for item in ingredients])
                    send_message(chat_id, f"Here’s your shopping list for *{meal}* 🛒:\n\n{formatted_items}")
                except Exception as e:
                    logger.error(f"Error fetching recipe/ingredients for '{meal}': {e}")
                    send_message(chat_id, "Oops! Something went wrong while fetching your recipe. Please try again later.")
                states[chat_id] = "start"

        save_states(states)
    except Exception as e:
        logger.error(f"Unhandled error processing update: {e}")

    return {"ok": True}
