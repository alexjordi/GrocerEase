from fastapi import FastAPI, Request
from pymongo import MongoClient
from pymongo.server_api import ServerApi
import os
import json
import logging
from datetime import datetime
from .functions.functions import (
    get_recipe,
    build_shopping_list,
    send_message,
    find_checkers_top_product,
    send_order_webhook
)
from .functions.mongo import *

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

if os.getenv("RENDER") is None:
    from dotenv import load_dotenv
    load_dotenv()

REQUIRED_ENV_VARS = ["WHATSAPP_TOKEN", "ORDER_WEBHOOK_URL", "WHATSAPP_PHONE_NUMBER_ID", "uri"]
missing_vars = [var for var in REQUIRED_ENV_VARS if not os.getenv(var)]
if missing_vars:
    error_msg = f"Missing required environment variables: {', '.join(missing_vars)}"
    logger.error(error_msg)
    raise RuntimeError(f"Cannot start app. {error_msg}")
else:
    logger.info("All required environment variables found ✅")

app = FastAPI()

# --- MongoDB setup ---
MONGO_URI = os.getenv("uri")
client = MongoClient(MONGO_URI, server_api=ServerApi('1'))
db_users = client.get_database("Users")
users_collection = db_users.get_collection("userStates")
db_products = client.get_database("ProductData")
products_collection = db_products.get_collection("Products")
recipes_collection = db_users.get_collection("Recipes")


# --- Helper for errors ---
def handle_error(chat_id: str, message: str, exc: Exception = None, reset: bool = True):
    if exc:
        logger.error(f"{message}: {exc}")
    else:
        logger.error(message)
    send_message(chat_id, "Oops! Something went wrong. Please try again later.")
    if reset:
        reset_user_state(chat_id, users_collection)


from fastapi.responses import PlainTextResponse

VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "x")

@app.get("/message")
async def verify_webhook(request: Request):
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        print("✅ Webhook verified successfully!")
        return PlainTextResponse(content=challenge, status_code=200)
    else:
        print("❌ Verification failed.")
        return PlainTextResponse(content="Verification failed", status_code=403)


# --- Webhook endpoint ---
@app.post("/message")
async def whatsapp_webhook(req: Request):
    try:
        update = await req.json()
        value = update["entry"][0]["changes"][0]["value"]
    except Exception as e:
        logger.error(f"Invalid WhatsApp payload: {e}")
        return {"ok": False}

    if "messages" not in value:
        return {"ok": True}

    message = value["messages"][0]
    chat_id = message["from"]

    # Detect message type (text or button reply)
    msg_type = message.get("type")
    text = ""

    if msg_type == "text":
        text = message["text"]["body"].strip()
    elif msg_type == "interactive":
        interactive = message["interactive"]
        if interactive["type"] == "button_reply":
            text = interactive["button_reply"]["title"]
            reply_id = interactive["button_reply"]["id"]
            logger.info(f"Button pressed: {reply_id} ({text})")
        elif interactive["type"] == "list_reply":
            text = interactive["list_reply"]["title"]
            reply_id = interactive["list_reply"]["id"]
            logger.info(f"List item selected: {reply_id} ({text})")
    else:
        logger.warning(f"Unhandled message type: {msg_type}")
        return {"ok": True}

    logger.info(f"Received from {chat_id}: {text}")

    # --- Continue with your state machine logic ---
    user_info = get_user_state(chat_id, users_collection)
    state = user_info.get("state", "start")

    if text.lower() in ["/start", "restart", "🔄 restart"]:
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

    # --- State machine ---
    if state == "start":
        send_message(
            chat_id,
            "Hey 👋 What do you want to do today?",
            buttons=[
                {"type": "reply", "reply": {"id": "create_meal", "title": "🛒 Create Meal"}},
                {"type": "reply", "reply": {"id": "restart", "title": "🔄 Restart"}}
            ]
        )
        update_user_state(chat_id, "choose_option", users_collection)

    elif state == "choose_option":
        if "create" in text.lower() or "🛒" in text:
            send_message(chat_id, "Great! 🍳 What meal do you have in mind?")
            update_user_state(chat_id, "waiting_for_meal", users_collection)
        else:
            send_message(
                chat_id,
                "Please choose one of the options 👇",
                buttons=[
                    {"type": "reply", "reply": {"id": "create_meal", "title": "🛒 Create Meal"}},
                    {"type": "reply", "reply": {"id": "restart", "title": "🔄 Restart"}}
                ]
            )

    elif state == "waiting_for_meal":
        meal = text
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

    elif state == "offer_recipe":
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
            else:
                send_message(chat_id, "Sorry, I couldn't find the recipe instructions 😔")

        elif "order" in text.lower() or "🛍️" in text:
            recipe_data = get_recipe_from_db(chat_id, recipes_collection)
            if recipe_data:
                send_order_webhook(chat_id, recipe_data)
                send_message(chat_id, "🛍️ Your order has been submitted! We'll confirm soon ✅")
            else:
                send_message(chat_id, "Couldn’t find your recipe for ordering 😕")

        elif "no" in text.lower() or "❌" in text:
            send_message(chat_id, "No problem! Feel free to start again anytime 👍")
            reset_user_state(chat_id, users_collection)

    else:
        send_message(chat_id, "I'm not sure how we got here! Let's start over 🔄")
        reset_user_state(chat_id, users_collection)

    return {"ok": True}



# --- Health check endpoint ---
@app.get("/")
async def root():
    return {"status": "Bot is running", "timestamp": datetime.utcnow().isoformat()}


@app.get("/health")
async def health_check():
    try:
        client.admin.command("ping")
        return {"status": "healthy", "database": "connected", "timestamp": datetime.utcnow().isoformat()}
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return {
            "status": "unhealthy",
            "database": "disconnected",
            "error": str(e),
            "timestamp": datetime.utcnow().isoformat(),
        }
