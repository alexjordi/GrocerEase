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

REQUIRED_ENV_VARS = ["SPOONACULAR_KEY", "TELEGRAM_TOKEN", "GEMINI_API_KEY", "SHORT_IO_KEY", "uri"]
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


# --- Webhook endpoint ---
@app.post("/message")
async def telegram_webhook(req: Request):
    try:
        update = await req.json()
    except json.JSONDecodeError:
        logger.error("Invalid JSON received in webhook")
        return {"ok": False, "error": "Invalid JSON"}

    if "message" not in update:
        return {"ok": True}  # ignore updates without message

    chat_id = str(update["message"]["chat"]["id"])
    text = update["message"].get("text", "").strip()

    # Get user state
    user_info = get_user_state(chat_id, users_collection)
    state = user_info.get("state", "start")

    # Restart command (works from any state)
    if text.lower() in ["/restart", "/start", "restart", "🔄 restart"]:
        reset_user_state(chat_id, users_collection)
        send_message(
            chat_id,
            "Starting fresh! 🔄\n\nHey 👋 What do you want to do today?",
            reply_markup={
                "keyboard": [["🛒 Create Meal"]],
                "one_time_keyboard": False,
                "resize_keyboard": True,
            },
        )
        update_user_state(chat_id, "choose_option", users_collection)
        return {"ok": True}

    # --- State machine ---
    if state == "start":
        send_message(
            chat_id,
            "Hey 👋 What do you want to do today?",
            reply_markup={
                "keyboard": [["🛒 Create Meal"], ["🔄 Restart"]],
                "one_time_keyboard": False,
                "resize_keyboard": True,
            },
        )
        update_user_state(chat_id, "choose_option", users_collection)

    elif state == "choose_option":
        if "Create" in text or "🛒" in text:
            send_message(chat_id, 
                         "Great! 🍳 What meal do you have in mind? Eg. Spaghetti Bolognese.",
                         reply_markup={"remove_keyboard": True}
                         )
            update_user_state(chat_id, "waiting_for_meal", users_collection)
        else:
            send_message(chat_id, 
                         "Please choose one of the options 👇",
                         reply_markup={
                         "keyboard": [["🛒 Create Meal"], ["🔄 Restart"]],
                         "one_time_keyboard": False,
                         "resize_keyboard": True,
            })

    elif state == "waiting_for_meal":
        meal = text
        try:
            send_message(chat_id, f"🔍 Searching for '{meal}'...")
            recipe_response = get_recipe(meal)

            # Enrich with product data
            enriched_recipe = find_checkers_top_product(recipe_response, products_collection)
            message = build_shopping_list(enriched_recipe)

            # Save recipe
            save_recipe(chat_id, recipe_response, recipes_collection)

            # Send list + ask if they want instructions
            send_message(chat_id, message)
            send_message(
                chat_id,
                "Would you like the recipe instructions? 📝",
                reply_markup={
                    "keyboard": [["✅ Yes, send recipe"], ["🛍️ Order"], ["❌ No thanks"]],
                    "one_time_keyboard": True,
                    "resize_keyboard": True,
                },
            )
            update_user_state(chat_id, "offer_recipe", users_collection)

        except Exception as e:
            handle_error(chat_id, f"Error fetching recipe for '{meal}'", e)

    elif state == "offer_recipe":
        if "recipe" in text.lower() or "✅" in text:
            try:
                recipe_data = get_recipe_from_db(chat_id, recipes_collection)
                if recipe_data and "instructions" in recipe_data:
                    instructions = recipe_data["instructions"]
                    recipe_message = "📝 *Recipe Instructions:*\n\n"
                    recipe_message += "\n\n".join(f"{i+1}. {step}" for i, step in enumerate(instructions))
                    send_message(chat_id, recipe_message)
                    send_message(chat_id, 
                                 "Enjoy your cooking! 👨‍🍳 Add these items to your cart?",
                                  reply_markup={
                                      "keyboard": [["🛍️ Order"], ["❌ No thanks"]],
                                      "one_time_keyboard": True,
                                      "resize_keyboard": True}
                                )
                else:
                    send_message(chat_id, "Sorry, I couldn't find the recipe instructions.")
            except Exception as e:
                handle_error(chat_id, f"Error retrieving recipe for chat_id {chat_id}", e, reset=False)

        elif "order" in text.lower() or "🛍️" in text:
            if chat_id == "8011429610":  # test user
                try:
                    recipe_data = get_recipe_from_db(chat_id, recipes_collection)
                    if recipe_data:
                        send_order_webhook(chat_id, recipe_data)
                        update_user_state(chat_id, "awaiting_order_confirmation", users_collection)
                        send_message(chat_id, "🛍️ Your order has been submitted! We'll send you a confirmation shortly.")
                    else:
                        send_message(chat_id, "Sorry, I couldn't find your recipe to place an order.")
                        reset_user_state(chat_id, users_collection)
                except Exception as e:
                    handle_error(chat_id, f"Error placing order for {chat_id}", e)
            else:
                send_message(chat_id, "🚧 Order placement is not yet available. Stay tuned!")
                reset_user_state(chat_id, users_collection)

        elif "No" in text or "❌" in text:
            send_message(chat_id, "No problem! Feel free to start again anytime. 👍")
            reset_user_state(chat_id, users_collection)

        else:
            send_message(chat_id, "Please choose one of the options 👇")
    else:
        send_message(chat_id, "I'm not sure how we got here! Let's start over. 🔄")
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
