from fastapi import FastAPI, Request
from pymongo import MongoClient
from pymongo.server_api import ServerApi
import os
import json
import logging
from datetime import datetime, timedelta
from .functions.functions import get_recipe, display_shopping_list, send_message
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

# --- Webhook endpoint ---
@app.post("/message")
async def telegram_webhook(req: Request):
    try:
        update = await req.json()
    except json.JSONDecodeError:
        logger.error("Invalid JSON received in webhook")
        return {"ok": False, "error": "Invalid JSON"}

    try:
        if "message" in update:
            chat_id = str(update["message"]["chat"]["id"])
            text = update["message"].get("text", "").strip()
            
            # Get current user state from MongoDB
            user_info = get_user_state(chat_id, users_collection)
            state = user_info.get("state", "start")

            # Handle restart command at any time
            if text.lower() in ["/restart", "/start", "restart", "🔄 restart"]:
                reset_user_state(chat_id, users_collection)
                send_message(
                    chat_id,
                    "Starting fresh! 🔄\n\nHey 👋 What do you want to do today?",
                    reply_markup={
                        "keyboard": [["🛒 Create Meal"], ["📂 View lists"], ["🔄 Restart"]],
                        "one_time_keyboard": False,
                        "resize_keyboard": True,
                    },
                )
                update_user_state(chat_id, "choose_option", users_collection)
                return {"ok": True}

            if state == "start":
                send_message(
                    chat_id,
                    "Hey 👋 What do you want to do today?",
                    reply_markup={
                        "keyboard": [["🛒 Create Meal"], ["📂 View lists"], ["🔄 Restart"]],
                        "one_time_keyboard": False,
                        "resize_keyboard": True,
                    },
                )
                update_user_state(chat_id, "choose_option", users_collection)

            elif state == "choose_option":
                if "Create" in text or "🛒" in text:
                    send_message(chat_id, "Great! 🍳 What meal do you have in mind? Eg. Spaghetti Bolognese.")
                    update_user_state(chat_id, "waiting_for_meal", users_collection)
                elif "View" in text or "📂" in text:
                    send_message(chat_id, "📂 Feature coming soon!")
                else:
                    send_message(chat_id, "Please choose one of the options 👇")

            elif state == "waiting_for_meal":
                meal = text
                try:
                    send_message(chat_id, f"🔍 Searching for '{meal}'...")
                    recipe_response = get_recipe(meal)
                    
                    # Save recipe to MongoDB
                    save_recipe(chat_id, recipe_response, recipes_collection)
                    
                    # Rory's function to choose the right product from the database, ideally done as a batch job for time
                    message = display_shopping_list(recipe_response, products_collection)
                    send_message(chat_id, message)
                    
                    # Ask if they want the recipe steps
                    send_message(
                        chat_id,
                        "Would you like the recipe instructions? 📝",
                        reply_markup={
                            "keyboard": [["✅ Yes, send recipe"], ["❌ No thanks"], ["🔄 Restart"]],
                            "one_time_keyboard": True,
                            "resize_keyboard": True,
                        },
                    )
                    update_user_state(chat_id, "offer_recipe", users_collection)
                    
                except Exception as e:
                    logger.error(f"Error fetching recipe/ingredients for '{meal}': {e}")
                    send_message(chat_id, "Oops! Something went wrong while fetching your recipe. Please try again later.")
                    reset_user_state(chat_id, users_collection)

            elif state == "offer_recipe":
                if "Yes" in text or "✅" in text:
                    try:
                        # Retrieve recipe from MongoDB
                        recipe_data = get_recipe_from_db(chat_id, recipes_collection)
                        
                        if recipe_data and "instructions" in recipe_data:
                            instructions = recipe_data["instructions"]
                            
                            # Format the instructions
                            recipe_message = "📝 *Recipe Instructions:*\n\n"
                            for i, step in enumerate(instructions, 1):
                                recipe_message += f"{i}. {step}\n\n"
                            
                            send_message(chat_id, recipe_message)
                            send_message(chat_id, "Enjoy your cooking! 👨‍🍳")
                        else:
                            send_message(chat_id, "Sorry, I couldn't find the recipe instructions.")
                    except Exception as e:
                        logger.error(f"Error retrieving recipe for chat_id {chat_id}: {e}")
                        send_message(chat_id, "Oops! Something went wrong retrieving the recipe.")
                    
                    reset_user_state(chat_id, users_collection)

                elif "No" in text or "❌" in text:
                    send_message(chat_id, "No problem! Feel free to start again anytime. 👍")
                    reset_user_state(chat_id, users_collection)
                else:
                    send_message(chat_id, "Please choose one of the options 👇")
                
    except Exception as e:
        logger.error(f"Unhandled error processing update: {e}")
        return {"ok": False, "error": str(e)}

    return {"ok": True}

@app.get("/")
async def root():
    return {"status": "Bot is running", "timestamp": datetime.utcnow().isoformat()}


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    try:
        # Test MongoDB connection
        client.admin.command('ping')
        return {
            "status": "healthy",
            "database": "connected",
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return {
            "status": "unhealthy",
            "database": "disconnected",
            "error": str(e),
            "timestamp": datetime.utcnow().isoformat()
        }
