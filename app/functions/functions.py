import requests
from pymongo import MongoClient
from pymongo.server_api import ServerApi
import os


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

def display_shopping_list(id, api_key):
    ingredient_url = f'https://api.spoonacular.com/recipes/{id}/information'
    info_params = {'apiKey': api_key}

    ingredient_response = requests.get(ingredient_url, params=info_params).json()

    ingredients = []
    for item in ingredient_response['extendedIngredients']:
        metric = item.get('measures', {}).get('metric', {})
        amount = metric.get('amount', item['amount'])
        unit = metric.get('unitLong', item['unit'])

        # Convert float to int if whole number
        if isinstance(amount, float) and amount.is_integer():
            amount = int(amount)

        meta_str = f" ({', '.join(item['meta'])})" if item.get('meta') else ""
        ingredients.append(f"• {amount} {unit} {item['name']}{meta_str}")

    # Gather recipe info
    title = ingredient_response['title']
    image = ingredient_response['image']
    ready_in = ingredient_response['readyInMinutes']
    servings = ingredient_response['servings']

    # Build the message string
    shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes | 🍴 Servings: {servings}\n\n🛒 *Ingredients:*\n"
    shopping_list += "\n".join(ingredients)
    shopping_list += f"\n\n🖼 Image: {image}"
    
    return shopping_list

def find_checkers_ingredients(ingredients):
    uri = os.getenv("uri")
    if not uri:
        raise ValueError("MongoDB Atlas URI not found in environment variables.")
    
    client = MongoClient(uri, server_api=ServerApi('1'))
    collection = client["ProductData"]["Products"]

    results_by_ingredient = {}

    for ingredient in ingredients:
        name = ingredient['name']
        category = ingredient['category']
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
                                    "score": { "boost": { "value": 5 } }
                                }
                            },
                            {
                                "text": {
                                    "query": category,
                                    "path": "displayCategories",
                                    "score": { "boost": { "value": 1 } }
                                }
                            }
                        ]
                    }
                }
            },
            {
                "$addFields": {
                    "score": { "$meta": "searchScore" }
                }
            },
            {
                "$sort": { "score": -1 }
            },
            {
                "$limit": 5
            }
        ]

        results = list(collection.aggregate(pipeline))
        results_by_ingredient[name] = results

    return results_by_ingredient
