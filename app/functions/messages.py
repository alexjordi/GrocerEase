import requests
import os
from datetime import datetime
import uuid
from .mongo import *
from .functions import get_recipe, build_shopping_list, find_checkers_top_product, send_order_webhook, get_inspiration
import traceback
from .logger import make_logger

### Connections ###
def send_message(chat_id: str, text: str, buttons: list[dict] = None, interactive: dict = None, ctx: dict = None):
    """Send message via WhatsApp Cloud API."""
    request_id = ctx.get("request_id", "-") if ctx else "-"
    log = make_logger(request_id)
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
            log.info(f"Sent message to {chat_id}: {response.status_code}")
        else:
            raise Exception(f"Failed to send message: {response.status_code} - {response.text}")
    except Exception as e:
        log.error(f"Error sending message to {chat_id}: {e}")


def send_typing_indicator(message_id: str, ctx: dict):
    """Send typing indicator to WhatsApp"""
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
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
    log.info(f"Sent typing indicator for message {message_id}")


def restart(chat_id: str, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    reset_user_state(chat_id, ctx)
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
    
    send_message(chat_id, "", interactive=lists, ctx=ctx)
    update_user_state(chat_id, "choose_option", ctx)
    log.info(f"Restarted session for {chat_id}")
    return {"ok": True}


def start(chat_id: str, ctx: dict):
    restart(chat_id, ctx)
    return {"ok": True}


def choose_option(chat_id: str, reply_id: str, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    if reply_id == "create_meal":
        send_message(
            chat_id,
            "Great! What meal would you like to create? Eg. Tacos, Spaghetti Bolognese, Burgers",
            ctx=ctx
        )
        update_user_state(chat_id, "waiting_for_meal", ctx)
        log.info(f"User {chat_id} chose create_meal")
    elif reply_id == "inspire_me":
        send_message(chat_id, "Awesome! Please list the ingredients you have. Eg. Mince, Tomatoes, Rice", ctx=ctx)
        update_user_state(chat_id, "waiting_for_inspiration", ctx)
        log.info(f"User {chat_id} chose inspire_me")
    else:
        log.warning(f"User {chat_id} sent unknown reply_id: {reply_id}")
        restart(chat_id, ctx)

    return {"ok": True}


def handle_meal_input(chat_id: str, meal: str, state: str, ctx: dict, message_id):
    #meal is both meal name or ingredients based on the state
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    advanced_users = ["27712296906"] #define advanced users for access to order flow
    try:
        if state == 'waiting_for_inspiration':  
            log.info(f"Fetching inspiration for {chat_id} with ingredients: {meal}")
            send_message(chat_id, f"🥣 Mixing up a meal...", ctx=ctx)
            update_user_state(chat_id, "processing", ctx)
            send_typing_indicator(message_id, ctx)
            recipe_response = get_inspiration(meal, ctx)
            recipe_id = save_recipe(chat_id, recipe_response, state, ctx)
            enriched = find_checkers_top_product(recipe_response, ctx)
            message = build_shopping_list(enriched, ctx)
            send_message(chat_id, message, ctx=ctx)
            if chat_id in advanced_users:
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ],
                    ctx=ctx
                )
            else:
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ],
                    ctx=ctx
                )
            update_user_state(chat_id, "offer_recipe", ctx)

        elif state == 'waiting_for_meal':
            log.info(f"Fetching recipe for {chat_id}: {meal}")
            send_message(chat_id, f"🔍 Searching for '{meal}'...", ctx=ctx)
            update_user_state(chat_id, "processing", ctx)
            meal = meal.lower().strip()
            send_typing_indicator(message_id, ctx)
            recipe_response = get_recipe(meal, ctx)
            recipe_response['name'] = meal
            recipe_id = save_recipe(chat_id, recipe_response, state, ctx)
            enriched = find_checkers_top_product(recipe_response, ctx)
            message = build_shopping_list(enriched, ctx)
            
            send_message(chat_id, message, ctx=ctx)
            if chat_id in advanced_users:
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ],
                    ctx=ctx
                )
            else:
                send_message(
                    chat_id,
                    "Would you like the recipe instructions? 📝",
                    buttons=[
                        {"type": "reply", "reply": {"id": "send_recipe", "title": "✅ Yes, send recipe"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ],
                    ctx=ctx
                )
            update_user_state(chat_id, "offer_recipe", ctx)

        else:
            log.warning(f"Unexpected state '{state}' in handle_meal_input for {chat_id}")
            send_message(chat_id, "I'm not sure how we got here! Let's start over 🔄", ctx=ctx)
            reset_user_state(chat_id, ctx)
            return {"ok": False}
                
        order = {
            "chat_id": chat_id,
            "status": "suggested",
            "amount": enriched["price"],
            "order_number": str(uuid.uuid4()),
            "saved_at": datetime.utcnow(),
            "recipe": recipe_id,
            "ingredients": enriched["ingredients"]
        }
        save_order(chat_id, order, ctx)
        log.info(f"Order saved for {chat_id}")
    except Exception as e:
        send_message(chat_id, f"Error fetching recipe for '{meal}' 😕", ctx=ctx)
        log.error(f"Exception in handle_meal_input for {chat_id}: {e}")
        log.error(traceback.format_exc())
        return {"ok": False, "traceback": traceback.format_exc()}
    return {"ok": True}


def offer_recipe(chat_id: str, reply_id: str, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    advanced_users = ["27712296906"]
    if reply_id == "send_recipe":
        recipe_data = get_recipe_from_db(chat_id, ctx)
        if recipe_data and "instructions" in recipe_data:
            steps = recipe_data["instructions"]
            send_message(chat_id, "📝 Recipe Instructions:\n\n" + "\n\n".join(f"{i+1}. {s}" for i, s in enumerate(steps)), ctx=ctx)
            if chat_id in advanced_users:
                send_message(
                    chat_id,
                    "Enjoy your cooking! 👨‍🍳 Add these items to your cart?",
                    buttons=[
                        {"type": "reply", "reply": {"id": "order", "title": "🛍️ Order"}},
                        {"type": "reply", "reply": {"id": "no_thanks", "title": "❌ No thanks"}}
                    ],
                    ctx=ctx
                )
            else: 
                send_message(chat_id, "Enjoy your cooking! 👨‍🍳 Thanks for trying our Demo!", ctx=ctx)
                reset_user_state(chat_id, ctx)
                return {"ok": True}
            return {"ok": True}
        else:
            log.warning(f"No recipe instructions found for {chat_id}")
            send_message(chat_id, "Sorry, I couldn't find the recipe instructions 😔", ctx=ctx)
            return {"ok": True}

    elif reply_id == "order":
        order = get_order_from_db(chat_id, ctx)
        order_number = order["order_number"]
        update_order_status(order_number, "pending", ctx)
        log.info(f"Order {order_number} set to pending for {chat_id}")

        location_request = {
            "type": "location_request_message",
            "body": {
            "text": "Let's start by getting your location 📍"
            },
            "action": {
            "name": "send_location"
            }
        }
        
        send_message(chat_id, "", interactive=location_request, ctx=ctx)
        update_user_state(chat_id, "location_requested", ctx)
        return {"ok": True}

    elif reply_id == "no_thanks":
        send_message(chat_id, "No problem! Feel free to start again anytime 👍", ctx=ctx)
        reset_user_state(chat_id, ctx)
        log.info(f"User {chat_id} declined, session reset")
        return {"ok": True}

    
def get_location(chat_id: str, location_payload, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)

    breakpoint()
    name = location_payload['name']
    latitude = location_payload['latitude']
    lng = location_payload['longitude']
    address = location_payload['address']

    log.info(f"Location received for {chat_id}: {name}, {address} ({latitude}, {lng})")
    send_message(chat_id, f"Delivery address set to {address}📍. Adding items to your cart...🛒", ctx=ctx)
    order = get_order_from_db(chat_id, ctx)
    send_order_webhook(chat_id, order['ingredients'], ctx)
    order_number = order["order_number"]
    update_order_status(order_number, "confirmed", ctx)
    log.info(f"Order {order_number} confirmed for {chat_id}")
    send_message(chat_id, f"Mock payment processing complete....", ctx=ctx)
    send_message(chat_id, f"✅ Your order is confirmed and will be delivered to {name}, {address} soon!", ctx=ctx)
    reset_user_state(chat_id, ctx)
    return {"ok": True}
