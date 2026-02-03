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


def save_recipe(chat_id: str, recipe_response: dict, recipes_collection, source: str):
    """Save recipe to MongoDB - inserts a new document each time to track all interactions
    and return the inserted document's ObjectId.
    """
    result = recipes_collection.insert_one({
        "chat_id": chat_id,
        "recipe": recipe_response,
        "saved_at": datetime.utcnow(),
        "name": recipe_response.get("name", "Unnamed Recipe"),
        "source":source
    })
    logger.info(f"Saved recipe for user {chat_id} with _id={result.inserted_id}")
    return result.inserted_id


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


def save_order(chat_id: str, order: dict, orders_collection):
    """Insert customer order into MongoDB"""
    
    orders_collection.insert_one(order)
    logger.info(f"Saved order for user {chat_id}")
    return None


def get_order_from_db(chat_id: str, orders_collection):
    """Retrieve most recent recipe from MongoDB"""
    result = orders_collection.find_one(
        {"chat_id": chat_id},
        sort=[("saved_at", -1)]  # Sort by saved_at descending to get most recent
    )
    if result:
        logger.info(f"Retrieved most recent order for user {chat_id}")
        return result["order_number"]
    
    return None


def update_order_status(order_number: str, status: str, orders_collection):
    """Update order status in MongoDB"""
    result = orders_collection.update_one(
        {"order_number": order_number},
        {
            "$set": {
                "status": status,
                "last_updated": datetime.utcnow()
            }
        }
    )
    if result.matched_count:
        logger.info(f"Updated order {order_number} to status '{status}'")
    else:
        logger.warning(f"No order found with order_number {order_number}")


def check_for_cached_recipe(recipes_collection, recipe_name: str):
    result = recipes_collection.find_one(
        {
            "recipe.name": recipe_name
        },
        {
            "recipe.chat_id": 0,
            "recipe.saved_at": 0
        }
    )

    if result:
        logger.info(f"Found cached recipe for '{recipe_name}'")
        return result["recipe"]
    else:
        return None
