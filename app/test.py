from pymongo import MongoClient
from pymongo.server_api import ServerApi
import os
from dotenv import load_dotenv
import requests

load_dotenv()  # load .env variables

def get_recipe(recipe, api_key):
    url = 'https://api.spoonacular.com/recipes/complexSearch'
    params = {'query': recipe, 
              'number': 1, 
              'sort': 'meta-score',
              'sortDirection':'desc',
              'apiKey': api_key}              

    response = requests.get(url, params=params).json()
    id = response['results'][0]['id']
    return id


def find_checkers_top_product(ingredients):
    """Query Atlas for each ingredient, return only the top product based on boosted name/category match."""
    uri = os.getenv("uri")
    if not uri:
        raise ValueError("MongoDB Atlas URI not found in environment variables.")
    
    client = MongoClient(uri, server_api=ServerApi('1'))
    collection = client["ProductData"]["Products"]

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


def display_shopping_list(recipe_id, api_key):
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
    checkers_results = find_checkers_top_product(ingredients_for_search)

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

        shopping_list += f"• {amount} {unit} {name}{meta_str}\n"

        top_product = checkers_results.get(name)
        if top_product:
            # Telegram/Discord clickable link
            product_url = top_product.get('url', 'No URL')
            product_name = top_product.get('name', 'Unknown')
            price = top_product.get('priceWithoutDecimal', 'N/A')
            if price != 'N/A':
                price = f"{price/100:2f}"  # Convert cents to Rands
            shopping_list += f"    - [{product_name}]({product_url}) | R{price}\n"

    shopping_list += f"\n🖼 Image: {image}"

    return shopping_list

id = get_recipe("spaghetti bolgnese", os.getenv("SPOONACULAR_KEY"))
test = display_shopping_list(id, os.getenv("SPOONACULAR_KEY"))
breakpoint()


