from fastapi import FastAPI, Request
import requests
import os
import json
from .functions.functions import get_recipe, get_ingredients


# Only load dotenv locally (not in Render)
if os.getenv("RENDER") is None:  # Render automatically sets RENDER env var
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
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_states(states):
    with open(STATE_FILE, "w") as f:
        json.dump(states, f)


def send_message(chat_id, text, reply_markup=None):
    data = {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}
    if reply_markup:
        data["reply_markup"] = reply_markup
    requests.post(f"{API_URL}/sendMessage", json=data)


# --- Webhook endpoint ---
@app.post("/message")
async def telegram_webhook(req: Request):
    update = await req.json()

    states = load_states()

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

        # Call Spoonacular APIs
        recipe_id = get_recipe(meal, SPOONACULAR_KEY)
        ingredients = get_ingredients(recipe_id, SPOONACULAR_KEY)

        # Optional: sort alphabetically for readability
        ingredients.sort()
        formatted_items = "\n".join([f"• {item}" for item in ingredients])

        send_message(chat_id,f"Here’s your shopping list for *{meal}* 🛒:\n\n{formatted_items}")

        # Reset user state
        states[chat_id] = "start"


    save_states(states)
    return {"ok": True}
