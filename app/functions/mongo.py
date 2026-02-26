from datetime import datetime, timedelta
from .logger import make_logger

# Constants
STATE_TIMEOUT = timedelta(minutes=5)

def get_user_state(chat_id: str, users_collection, request_id: str = "-") -> dict:
    """Get user state from MongoDB"""
    log = make_logger(request_id)
    log.info(f"Getting state for user {chat_id}")
    user = users_collection.find_one({"chat_id": chat_id})
    
    if user:
        last_updated = user.get("last_updated")
        if last_updated:
            # Check if user has been inactive
            if datetime.utcnow() - last_updated > STATE_TIMEOUT:
                log.info(f"Resetting state for user {chat_id} due to inactivity")
                return reset_user_state(chat_id, users_collection, request_id)
        return {
            "state": user.get("state", "start"),
            "last_updated": last_updated
        }
    else:
        # New user - create initial state
        log.info(f"New user {chat_id}")
        return reset_user_state(chat_id, users_collection, request_id)


def update_user_state(chat_id: str, state: str, users_collection, request_id: str = "-"):
    """Update user state in MongoDB"""
    log = make_logger(request_id)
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
    log.info(f"Updated state for user {chat_id} to '{state}'")


def reset_user_state(chat_id: str, users_collection, request_id: str = "-") -> dict:
    """Reset user state to start"""
    log = make_logger(request_id)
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
    log.info(f"Reset state for user {chat_id}")
    return {"state": "start", "last_updated": None}


def save_recipe(chat_id: str, recipe_response: dict, recipes_collection, source: str, request_id: str = "-"):
    """Save recipe to MongoDB - inserts a new document each time to track all interactions
    and return the inserted document's ObjectId.
    """
    log = make_logger(request_id)
    result = recipes_collection.insert_one({
        "chat_id": chat_id,
        "recipe": recipe_response,
        "saved_at": datetime.utcnow(),
        "name": recipe_response.get("name", "Unnamed Recipe"),
        "source": source
    })
    log.info(f"Saved recipe for user {chat_id} with _id={result.inserted_id}")
    return result.inserted_id


def get_recipe_from_db(chat_id: str, recipes_collection, request_id: str = "-"):
    """Retrieve most recent recipe from MongoDB"""
    log = make_logger(request_id)
    result = recipes_collection.find_one(
        {"chat_id": chat_id},
        sort=[("saved_at", -1)]
    )
    if result and "recipe" in result:
        log.info(f"Retrieved most recent recipe for user {chat_id}")
        return result["recipe"]
    log.warning(f"No recipe found for user {chat_id}")
    return None


def save_order(chat_id: str, order: dict, orders_collection, request_id: str = "-"):
    """Insert customer order into MongoDB"""
    log = make_logger(request_id)
    orders_collection.insert_one(order)
    log.info(f"Saved order for user {chat_id}")
    return None


def get_order_from_db(chat_id: str, orders_collection, request_id: str = "-"):
    """Retrieve most recent order from MongoDB"""
    log = make_logger(request_id)
    result = orders_collection.find_one(
        {"chat_id": chat_id},
        sort=[("saved_at", -1)]
    )
    if result:
        log.info(f"Retrieved most recent order for user {chat_id}")
        return result
    
    return None


def update_order_status(order_number: str, status: str, orders_collection, request_id: str = "-"):
    """Update order status in MongoDB"""
    log = make_logger(request_id)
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
        log.info(f"Updated order {order_number} to status '{status}'")
    else:
        log.warning(f"No order found with order_number {order_number}")


def check_for_cached_recipe(recipes_collection, recipe_name: str, request_id: str = "-"):
    log = make_logger(request_id)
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
        log.info(f"Found cached recipe for '{recipe_name}'")
        return result["recipe"]
    else:
        return None

def check_for_cached_embedding(embedding_collection, ingredient_name: str, request_id: str = "-"):
    log = make_logger(request_id)
    result = embedding_collection.find_one(
        {
            "name": ingredient_name
        },
    )
    
    if result:
        log.info(f"Found cached embedding for '{ingredient_name}'")
        return result["embedding"]
    else:
        return None
