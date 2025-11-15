import requests
import os
from datetime import datetime
import logging
from .mongo import *
from .functions import get_recipe, build_shopping_list, find_checkers_top_product, send_order_webhook

# --- Logging setup ---
logging.basicConfig(level=logging.INFO,format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

### Connections ###
def send_message(chat_id: str, text: str, buttons: list[dict] = None):
    """Send message via WhatsApp Cloud API."""
    WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
    API_URL = f"https://graph.facebook.com/v24.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"

    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }

    if buttons:
        data = {
            "messaging_product": "whatsapp",
            "to": chat_id,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": text},
                "action": {"buttons": buttons}
            }
        }
    else:
        data = {
            "messaging_product": "whatsapp",
            "to": chat_id,
            "type": "text",
            "text": {"body": text}
        }

    try:
        response = requests.post(API_URL, headers=headers, json=data)
        logger.info(f"Sent message to {chat_id}: {response.status_code}")
    except Exception as e:
        logger.error(f"Error sending message to {chat_id}: {e}")

def restart(chat_id: str, users_collection):
    reset_user_state(chat_id, users_collection)
    send_message(
        chat_id,
        "Starting fresh! 🔄\n\nHey 👋 What do you want to do today?",
        buttons=[
            {"type": "reply", "reply": {"id": "create_meal", "title": "🛒 Create Meal"}}
        ]
    )
    update_user_state(chat_id, "choose_option", users_collection)
    return {"ok": True}

def start(chat_id: str, users_collection):
    send_message(
        chat_id,
        "Hey 👋 What do you want to do today?",
        buttons=[
            {"type": "reply", "reply": {"id": "create_meal", "title": "🛒 Create Meal"}},
            {"type": "reply", "reply": {"id": "restart", "title": "🔄 Restart"}}
        ]
    )
    update_user_state(chat_id, "choose_option", users_collection)
    return {"ok": True}

def choose_option(chat_id: str, text: str, users_collection):
    if "create" in text.lower():
        send_message(
            chat_id,
            "Great! What meal would you like to create? Eg. Tacos, Spaghetti Bolognese, Burgers"
        )
        update_user_state(chat_id, "waiting_for_meal", users_collection)
    else:
        send_message(
            chat_id,
            "Sorry, I didn't understand that. Please choose an option.",
            buttons=[
                {"type": "reply", "reply": {"id": "create_meal", "title": "🛒 Create Meal"}},
                {"type": "reply", "reply": {"id": "restart", "title": "🔄 Restart"}}
            ]
        )
    return {"ok": True}

def handle_meal_input(chat_id: str, meal: str, users_collection, products_collection, recipes_collection):
    try:
        send_message(chat_id, f"🔍 Searching for '{meal}'...")
        recipe_response = get_recipe(meal)
        enriched = find_checkers_top_product(recipe_response, products_collection)
        message = build_shopping_list(enriched)
        
        save_recipe(chat_id, recipe_response, recipes_collection)
        send_message(chat_id, message)
        send_message(
            chat_id,
            "Would you like the recipe instructions? 📝",
            buttons=[
                {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
            ]
        )
        update_user_state(chat_id, "offer_recipe", users_collection)
    except Exception as e:
        send_message(chat_id, f"Error fetching recipe for '{meal}' 😕")
        logger.error(e)
    return {"ok": True}

def offer_recipe(chat_id: str, text: str, users_collection, recipes_collection):
    if "recipe" in text.lower() or "✅" in text:
        recipe_data = get_recipe_from_db(chat_id, recipes_collection)
        if recipe_data and "instructions" in recipe_data:
            steps = recipe_data["instructions"]
            send_message(chat_id, "📝 Recipe Instructions:\n\n" + "\n\n".join(f"{i+1}. {s}" for i, s in enumerate(steps)))
            send_message(
                chat_id,
                "Enjoy your cooking! 👨‍🍳 Add these items to your cart?",
                buttons=[
                    {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                    {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                ]
            )
            return {"ok": True}
        else:
            send_message(chat_id, "Sorry, I couldn't find the recipe instructions 😔")
            return {"ok": True}

    elif "order" in text.lower() or "🛍️" in text:
        recipe_data = get_recipe_from_db(chat_id, recipes_collection)
        if recipe_data:
            send_order_webhook(chat_id, recipe_data)
            send_message(chat_id, "🛍️ Your order has been submitted! We'll confirm soon ✅")
            return {"ok": True}
        else:
            send_message(chat_id, "Couldn’t find your recipe for ordering 😕")
            return {"ok": True}

    elif "no" in text.lower() or "❌" in text:
        send_message(chat_id, "No problem! Feel free to start again anytime 👍")
        reset_user_state(chat_id, users_collection)
        return {"ok": True}