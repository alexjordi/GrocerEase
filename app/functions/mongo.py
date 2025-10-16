from pymongo import MongoClient
from pymongo.server_api import ServerApi
import logging
from datetime import datetime, timedelta

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

# Constants
STATE_TIMEOUT = timedelta(minutes=5)

def get_user_state(chat_id: str, users_collection) -> dict:
    """Get user state from MongoDB"""
    user = users_collection.find_one({"chat_id": chat_id})
    
    if user:
        last_updated = user.get("last_updated")
        if last_updated:
            # Check if user has been inactive
            if datetime.utcnow() - last_updated > STATE_TIMEOUT:
                logger.info(f"Resetting state for user {chat_id} due to inactivity")
                return reset_user_state(chat_id, users_collection)
        return {
            "state": user.get("state", "start"),
            "last_updated": last_updated
        }
    else:
        # New user - create initial state
        return reset_user_state(chat_id, users_collection)
    
def update_user_state(chat_id: str, state: str, users_collection):
    """Update user state in MongoDB"""
    users_collection.update_one(
        {"chat_id": chat_id},
        {
            "$set": {
                "chat_id": chat_id,
                "state": state,
                "last_updated": datetime.utcnow()
            }
        },
        upsert=True
    )
    logger.info(f"Updated state for user {chat_id} to '{state}'")

def reset_user_state(chat_id: str, users_collection) -> dict:
    """Reset user state to start"""
    users_collection.update_one(
        {"chat_id": chat_id},
        {
            "$set": {
                "chat_id": chat_id,
                "state": "start",
                "last_updated": datetime.utcnow()
            }
        },
        upsert=True
    )
    logger.info(f"Reset state for user {chat_id}")
    return {"state": "start", "last_updated": None}


def save_recipe(chat_id: str, recipe_response: dict, recipes_collection):
    """Save recipe to MongoDB - inserts a new document each time to track all interactions"""
    recipes_collection.insert_one({
        "chat_id": chat_id,
        "recipe": recipe_response,
        "saved_at": datetime.utcnow(),
        "name": recipe_response.get("name", "Unnamed Recipe")
    })
    logger.info(f"Saved recipe for user {chat_id}")
    return None


def get_recipe_from_db(chat_id: str, recipes_collection):
    """Retrieve most recent recipe from MongoDB"""
    result = recipes_collection.find_one(
        {"chat_id": chat_id},
        sort=[("saved_at", -1)]  # Sort by saved_at descending to get most recent
    )
    if result and "recipe" in result:
        logger.info(f"Retrieved most recent recipe for user {chat_id}")
        return result["recipe"]
    logger.warning(f"No recipe found for user {chat_id}")
    return None