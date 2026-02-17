import requests
import os
from datetime import datetime
import logging
import uuid
from .mongo import *
from .functions import get_recipe, build_shopping_list, find_checkers_top_product, send_order_webhook, get_inspiration
import traceback

# --- Logging setup ---
logging.basicConfig(level=logging.INFO,format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

### Connections ###
def send_message(chat_id: str, text: str, buttons: list[dict] = None, interactive: dict = None):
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
    elif interactive:
        data = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": chat_id,
            "type": "interactive",
            "interactive": interactive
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
        if response.status_code == 200:
            logger.info(f"Sent message to {chat_id}: {response.status_code}")
        else:
            raise Exception(f"Failed to send message: {response.status_code} - {response.text}")
    except Exception as e:
        logger.error(f"Error sending message to {chat_id}: {e}")

def send_typing_indicator(message_id: str):
    """Send typing indicator to WhatsApp"""
    WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
    url = f"https://graph.facebook.com/v24.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    data = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
        "typing_indicator": {
        "type": "text"}
    }
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    requests.post(url, json=data, headers=headers)

def restart(chat_id: str, users_collection):
    reset_user_state(chat_id, users_collection)
    lists = {
            "type": "list",
            "header": {
            "type": "text",
            "text": "Hey 👋 Welcome to GrocerEase, the easiest way to shop!"
            },
            "body": {
            "text": "Please select an option from the menu below 👇"
            },
            "footer": {
            "text": "Powered by GrocerEase 🚀"
            },
            "action": {
            "button": "Menu",
            "sections": [
                {
                "title": "Powered by GrocerEase 🚀",
                "rows": [
                    {
                    "id": "create_meal",
                    "title": "🍔 Create a Meal",
                    "description": "Select a meal and get your shopping list."
                    },
                    {
                    "id": "inspire_me",
                    "title": "🥕 Inspire Me",
                    "description": "List your ingredients and we'll suggest a meal."
                    }
                ]
                }
            ]
            }
        }
    
    send_message(chat_id, "", interactive=lists)
    update_user_state(chat_id, "choose_option", users_collection)
    return {"ok": True}

def start(chat_id: str, users_collection):
    restart(chat_id, users_collection)
    return {"ok": True}

def choose_option(chat_id: str, reply_id: str, users_collection):
    if reply_id == "create_meal":
        send_message(
            chat_id,
            "Great! What meal would you like to create? Eg. Tacos, Spaghetti Bolognese, Burgers"
        )
        update_user_state(chat_id, "waiting_for_meal", users_collection)
    elif reply_id == "inspire_me":
        send_message(chat_id, "Awesome! Please list the ingredients you have. Eg. Mince, Tomatoes, Rice")
        update_user_state(chat_id, "waiting_for_inspiration", users_collection)
    else:
        restart(chat_id, users_collection)

    return {"ok": True}

def handle_meal_input(chat_id: str, meal: str, state: str, users_collection, products_collection, 
                      recipes_collection, orders_collection, message_id):
    #meal is both meal name or ingredients based on the state
    advanced_users = ["27712296906"] #define advanced users for access to order flow
    try:
        if state == 'waiting_for_inspiration':  
            send_message(chat_id, f"🥣 Mixing up a meal...")
            # --- Typing indicator ON ---
            send_typing_indicator(message_id)
            update_user_state(chat_id, "processing", users_collection)
            recipe_response = get_inspiration(meal)# Save recipe to MongoDB
            recipe_id = save_recipe(chat_id, recipe_response, recipes_collection,state)
            enriched = find_checkers_top_product(recipe_response, products_collection)

            message = build_shopping_list(enriched)
            send_message(chat_id, message)
            if chat_id in advanced_users: #only offer order option for advanced users.
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ]
                )
            else: #other users get simplified flow.
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ]
                )
            update_user_state(chat_id, "offer_recipe", users_collection)

        elif state == 'waiting_for_meal':
            send_message(chat_id, f"🔍 Searching for '{meal}'...")
            send_typing_indicator(message_id)
            update_user_state(chat_id, "processing", users_collection)
            meal = meal.lower().strip()
            recipe_response = get_recipe(recipes_collection, meal)
            recipe_response['name'] = meal
            recipe_id = save_recipe(chat_id, recipe_response, recipes_collection,state)
            enriched = find_checkers_top_product(recipe_response, products_collection)
            message = build_shopping_list(enriched)
            
            send_message(chat_id, message)
            if chat_id in advanced_users: #only offer order option for advanced users.
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ]
                )
            else: #other users get simplified flow.
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ]
                )                
            update_user_state(chat_id, "offer_recipe", users_collection)

        else:
            send_message(chat_id, "I'm not sure how we got here! Let's start over 🔄")
            reset_user_state(chat_id, users_collection)
            return {"ok": False}
        price = 0
        
        for ingredient in enriched['ingredients']:
            if ingredient['priceWithoutDecimal']: 
                price += ingredient['priceWithoutDecimal']/100
                
        order = {
            "chat_id": chat_id,
            "status": "suggested",
            "amount": price,
            "order_number": str(uuid.uuid4()),
            "saved_at": datetime.utcnow(),
            "recipe": recipe_id,
            "ingredients": enriched["ingredients"]
        }
        save_order(chat_id, order, orders_collection)
    except Exception as e:
        send_message(chat_id, f"Error fetching recipe for '{meal}' 😕")
        logger.error(e)    
        logger.error(traceback.format_exc())   
        return {"ok": False, "traceback": traceback.format_exc()}
    return {"ok": True}

def offer_recipe(chat_id: str, reply_id: str, users_collection, recipes_collection, orders_collection):
    advanced_users = ["27712296906"] #define advanced users for access to order flow
    if reply_id == "send_recipe":
        recipe_data = get_recipe_from_db(chat_id, recipes_collection)
        if recipe_data and "instructions" in recipe_data:
            steps = recipe_data["instructions"]
            send_message(chat_id, "📝 Recipe Instructions:\n\n" + "\n\n".join(f"{i+1}. {s}" for i, s in enumerate(steps)))
            if chat_id in advanced_users:
                send_message(
                    chat_id,
                    "Enjoy your cooking! 👨‍🍳 Add these items to your cart?",
                    buttons=[
                        {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ]
                )
            else: 
                send_message(
                    chat_id,
                    "Enjoy your cooking! 👨‍🍳 Thanks for trying our Demo!"
                )
                # restart non-advanced users
                reset_user_state(chat_id, users_collection)
                return {"ok": True}
            return {"ok": True}
        else:
            send_message(chat_id, "Sorry, I couldn't find the recipe instructions 😔")
            return {"ok": True}

    elif reply_id == "order":
        order = get_order_from_db(chat_id, orders_collection)
        order_number = order["order_number"]
        update_order_status(order_number, "pending", orders_collection)

        location_request =  {
            "type": "location_request_message",
            "body": {
            "text": "Let's start by getting your location 📍"
            },
            "action": {
            "name": "send_location"
            }
        }
        
        send_message(chat_id, "", interactive=location_request)
        update_user_state(chat_id, "location_requested", users_collection)
        return {"ok": True}

    elif reply_id == "no_thanks":
        send_message(chat_id, "No problem! Feel free to start again anytime 👍")
        reset_user_state(chat_id, users_collection)
        return {"ok": True}
    
def get_location(chat_id: str, location_payload, users_collection, orders_collection):

    name = location_payload['name']
    latitude = location_payload['latitude']
    lng = location_payload['longitude']
    address = location_payload['address']

    send_message(chat_id, f"Delivery address set to {address}📍. Adding items to your cart...🛒")
    order = get_order_from_db(chat_id, orders_collection)
    send_order_webhook(chat_id, order['ingredients'])
    # Here you would integrate with a payment gateway and then update the order status accordingly
    order_number = order["order_number"]
    update_order_status(order_number, "confirmed", orders_collection)
    send_message(chat_id, f"Mock payment processing complete....")
    send_message(chat_id, f"✅ Your order is confirmed and will be delivered to {name}, {address} soon!")
    reset_user_state(chat_id, users_collection)
    return {"ok": True}

