import requests
from pymongo import MongoClient
from pymongo.server_api import ServerApi
import os
from datetime import datetime, timedelta
import logging

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

# Constants
STATE_TIMEOUT = timedelta(minutes=5)


def send_message(chat_id, text, reply_markup=None, disable_web_preview=True):
    TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
    API_URL = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
    
    data = {
        "chat_id": chat_id, 
        "text": text, 
        "parse_mode": "Markdown",
        "disable_web_page_preview": disable_web_preview
    }
    if reply_markup:
        data["reply_markup"] = reply_markup
    try:
        resp = requests.post(f"{API_URL}/sendMessage", json=data)
        resp.raise_for_status()
        logger.info(f"Sent message to {chat_id}")
        return resp.json()
    except requests.RequestException as e:
        logger.error(f"Failed to send message to {chat_id}: {e}")
        return None

def get_recipe(recipe, api_key):
    SPOONACULAR_KEY = os.getenv("SPOONACULAR_KEY")

    url = 'https://api.spoonacular.com/recipes/complexSearch'
    params = {'query': recipe, 
              'number': 1, 
              'sort': 'meta-score',
              'sortDirection':'desc',
              'apiKey': SPOONACULAR_KEY}              

    response = requests.get(url, params=params).json()
    id = response['results'][0]['id']
    return id

def find_checkers_top_product(ingredients, collection):
    """Query Atlas for each ingredient, return only the top product based on boosted name/category match."""
    uri = os.getenv("uri")
    if not uri:
        raise ValueError("MongoDB Atlas URI not found in environment variables.")

    top_results = {}

    for ingredient in ingredients:
        name = ingredient['name']
        category = ingredient.get('aisle', '')
        pipeline = [
            {
                "$search": {
                    "index": "default",
                    "compound": {
                        "should": [
                            {
                                "text": {
                                    "query": name,
                                    "path": "name",
                                    "score": {"boost": {"value": 5}}
                                }
                            },
                            {
                                "text": {
                                    "query": category,
                                    "path": "displayCategories",
                                    "score": {"boost": {"value": 1}}
                                }
                            }
                        ]
                    }
                }
            },
            {"$addFields": {"score": {"$meta": "searchScore"}}},
            {"$sort": {"score": -1}},
            {"$limit": 1},  # only top product
            {"$project": {"name": 1, "priceWithoutDecimal": 1, "product_url": 1, "score": 1}}
        ]

        results = list(collection.aggregate(pipeline))
        top_results[name] = results[0] if results else None

    return top_results

def display_shopping_list(recipe_id, api_key, collection):
    """Fetch recipe info and enrich ingredients with Checkers top product matches, formatted for Telegram/Discord."""
    ingredient_url = f'https://api.spoonacular.com/recipes/{recipe_id}/information'
    info_params = {'apiKey': api_key}

    ingredient_response = requests.get(ingredient_url, params=info_params).json()

    # Prepare ingredients for DB search
    ingredients_for_search = []
    for item in ingredient_response['extendedIngredients']:
        ingredients_for_search.append({
            "name": item['name'],
            "aisle": item.get('aisle', '')
        })

    # Get top product from Checkers DB
    checkers_results = find_checkers_top_product(ingredients_for_search, collection)

    # Build message string
    title = ingredient_response['title']
    image = ingredient_response['image']
    ready_in = ingredient_response['readyInMinutes']
    servings = ingredient_response['servings']

    shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes | 🍴 Servings: {servings}\n\n🛒 *Ingredients & Top Products:*\n"

    for item in ingredient_response['extendedIngredients']:
        name = item['name']
        metric = item.get('measures', {}).get('metric', {})
        amount = metric.get('amount', item['amount'])
        unit = metric.get('unitLong', item['unit'])
        if isinstance(amount, float) and amount.is_integer():
            amount = int(amount)
        meta_str = f" ({', '.join(item['meta'])})" if item.get('meta') else ""

        shopping_list += f"• {amount} {unit} {name}\n"

        top_product = checkers_results.get(name)
        if top_product:
            # Telegram/Discord clickable link
            product_url = top_product.get('product_url', 'No URL')
            product_name = top_product.get('name', 'Unknown')
            price = top_product.get('priceWithoutDecimal')
            if price is not None:
                try:
                    price = f"R{float(price)/100:.2f}"  # Format to 2 decimals
                except (ValueError, TypeError):
                    price = 'N/A'
            else:
                price = 'N/A'
            shopping_list += f"    - [{product_name}]({product_url}) | {price}\n"

    shopping_list += f"\n🖼 Image: {image}"

    return shopping_list


# --- MongoDB Helpers ---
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
