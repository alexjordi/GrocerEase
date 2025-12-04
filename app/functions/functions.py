import requests
import os
from datetime import datetime
import logging
from pydantic import BaseModel, ConfigDict
import json
from openai import OpenAI
from .mongo import check_for_cached_recipe
import uuid

# --- Logging setup ---
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

### Connections ###
def send_message(chat_id: str, text: str, buttons: list[dict] = None):
    """Send message via WhatsApp Cloud API."""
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
    else:
        data = {
            "messaging_product": "whatsapp",
            "to": chat_id,
            "type": "text",
            "text": {"body": text}
        }

    try:
        response = requests.post(API_URL, headers=headers, json=data)
        logger.info(f"Sent message to {chat_id}: {response.status_code}")
    except Exception as e:
        logger.error(f"Error sending message to {chat_id}: {e}")

def send_order_webhook(chat_id: str, enriched_response: dict):
    """Send order webhook to external service"""
    webhook_url = os.getenv("ORDER_WEBHOOK_URL")  # Set this in your environment variables
    
    if not webhook_url:
        logger.error("ORDER_WEBHOOK_URL not configured")
        raise ValueError("Webhook URL not configured")
    
    payload = {
        "chat_id": chat_id,
        "enriched_response": enriched_response,
        "status": "awaiting_order_confirmation",
        "timestamp": datetime.utcnow().isoformat()
    }
    
    try:
        response = requests.post(
            webhook_url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10
        )
        response.raise_for_status()
        logger.info(f"Order webhook sent successfully for chat_id {chat_id}")
    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to send order webhook for chat_id {chat_id}: {e}")
        raise
             
    except Exception as e:
        logger.error(f"Unhandled error processing update: {e}")
        return {"ok": False, "error": str(e)}

    return {"ok": True}

def get_recipe(recipes_collection, recipe_input):

    # First check if we already have the recipe
    recipe = check_for_cached_recipe(recipes_collection, recipe_input)
    if recipe:
        return recipe

    class Ingredient(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str
        amount: str
        unit: str
        category: str

    class Recipe(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str
        readyIn: int
        servings: int
        ingredients: list[Ingredient]
        instructions: list[str]
        allergens: list[str]
        vegan: bool
        vegetarian: bool
    
    schema = Recipe.model_json_schema()
    CATEGORIES = ["Meat","Fresh Vegetables","Fruits","Dairy","Bakery","Frozen","Snacks",
                  "Beverages","Pantry","Condiments","Household","Personal Care","Seafood",
                  "Pet","Other"]
    
    categories_str = ", ".join(CATEGORIES)


    instruction = f""""You are a recipe bot. You will create a recipe based on the meal description provided.
    The recipe should include a list of ingredients and step-by-step cooking instructions. 
    All measurements should be in metric and you should use shorthand units.
    You must make sure to include allergens in the recipe.
    You must use South African names and spelling for ingredients and cooking terms.
    You must not add descriptions to the ingredient names, "Onion" instead of "Onion (finely chopped)"

    Each ingredient should include a category from one of the following: {categories_str}
    """

    client = OpenAI()
    MODEL_NAME = "gpt-4o-mini"
    response = client.responses.create(
        model=MODEL_NAME,
        instructions=instruction,
        input=recipe_input,
        text={"format": {"type": "json_schema",
                "name": "Recipe",
                "strict": True,
                "schema": schema}
        }
        )

    return json.loads(response.output_text)

def get_inspiration(recipe_input):
    class Ingredient(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str
        amount: str
        unit: str
        category: str

    class Recipe(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str
        readyIn: int
        servings: int
        ingredients: list[Ingredient]
        instructions: list[str]
        allergens: list[str]
        vegan: bool
        vegetarian: bool
    
    schema = Recipe.model_json_schema()
    CATEGORIES = ["Meat","Fresh Vegetables","Fruits","Dairy","Bakery","Frozen","Snacks",
                  "Beverages","Pantry","Condiments","Household","Personal Care","Seafood",
                  "Pet","Other"]
    
    categories_str = ", ".join(CATEGORIES)


    instruction = f"""
    You are a recipe bot. Based on the list of ingredients provided by the user, you will suggest a creative and tasty meal idea.
    You may choose to use only some of the provided ingredients, not necessarily all of them.
    You may also introduce additional common ingredients if needed to complete the dish.

    Once you choose the meal, produce:
    1. A list of ingredients (metric units, shorthand, South African terminology).
    2. Step-by-step cooking instructions.
    3. Allergen information.
    4. Each ingredient must include a category chosen from: {categories_str}

    Rules:
    - Do not add descriptions to ingredient names (e.g., use "Onion" not "Onion (finely chopped)").
    - Use South African naming conventions for ingredients and cooking terms.
    - The recipe should be realistic, practical, and flavourful.
    """

    client = OpenAI()
    MODEL_NAME = "gpt-4o-mini"
    response = client.responses.create(
        model=MODEL_NAME,
        instructions=instruction,
        input=recipe_input,
        text={"format": {"type": "json_schema",
                "name": "Recipe",
                "strict": True,
                "schema": schema}
        }
        )

    return json.loads(response.output_text)

def choose_best_pantry_check(top_results: dict, dish: str) -> list[dict]:
    """
    Use AI to select the best matching grocery product for each ingredient and flag pantry staples.
    
    Args:
        top_results (dict): Maps ingredient names to lists of product options. Each product must 
                           have 'displayName' and 'displayCategories' keys.
        dish (str): Name of the dish being prepared (provides context for matching).
    
    Returns:
        list[dict]: Selections with keys:
                   - ingredient (str): Ingredient name
                   - selectedIndex (int | None): Index of selected product, or None if no match
                   - pantryItem (bool): True if likely already available (salt, pepper, etc.)
    
    Raises:
        OpenAIError: If API call fails
        JSONDecodeError: If response cannot be parsed
    """
    
    client = OpenAI()
    
    MODEL_NAME = "gpt-4o-mini"

    class IngredientSelection(BaseModel):
        model_config = ConfigDict(extra="forbid")
        ingredient: str
        selectedIndex: int | None  # None if no suitable option
        pantryItem: bool

    class BatchSelection(BaseModel):
        model_config = ConfigDict(extra="forbid")
        selections: list[IngredientSelection]

    schema = BatchSelection.model_json_schema()

    # Build a payload of all ingredients + options
    batch_options = []
    for ingredient, options in top_results.items():
        relevant_keys = ['displayName', 'displayCategories']
        cleaned_options = [{key: option[key] for key in relevant_keys} for option in options]
        batch_options.append({
            "ingredient": ingredient,
            "options": cleaned_options
        })

    instruction = f"""
    You are a professional grocery shopper helping a chef prepare {dish}. 
    Your task is to carefully select the best grocery product for each ingredient, and add a true/false flag to each selection to indicate whether the product is in the following pantry list: 
    [salt , pepper, canola oil, sunflower oil, olive oil, cooking oil, vinegar, flour]

    Rules:
    1. Only choose items that are a clear semantic match to the ingredient.
    2. Reject options that are unrelated or inappropriate (e.g., wrong cut of meat, wrong flavour, wrong category).
    3. If no option is suitable, return null for selectedIndex.
    4. Flag ingredients that are a semantic match to an item on the pantry list provided. 

    Process:
    - For each ingredient, look at the provided list of options.
    - Return ONLY the index (0-based) of the selected option, and a boolean value for indicating whether the item is in the pantry list. 
    - Do not return the option itself.
    - Follow the exact JSON schema.

    Example:
    Ingredient: Chicken Breast
    Options: [
      {{"displayName": "Free Range Chicken Breast 1kg", "displayCategories": ["Meat"]}},
      {{"displayName": "Chicken Wings 1kg", "displayCategories": ["Meat"]}}
    ]
    Answer: {{"ingredient": "Chicken Breast", "selectedIndex": 0, "pantryItem": false}}

    Now process the following ingredient-option sets.
    """
    
    response = client.responses.create(
        model=MODEL_NAME,
        instructions=instruction,
        input=json.dumps(batch_options),
        text={
            "format": {
                "type": "json_schema",
                "name": "BatchSelection",
                "strict": True,
                "schema": schema
            }
        }
    )

    batch_response = json.loads(response.output_text)
    
    # Return the selections
    return batch_response["selections"]

def find_checkers_top_product(recipe_response, collection):
    """Query Atlas for each ingredient, return only the top product based on boosted name/category match."""
    ingredients = recipe_response['ingredients']
    names = [ing['name'] for ing in ingredients]
    embedding_texts = [f"Ingredient: {ing['name']} (category: {ing['category']})" for ing in ingredients]
    # batch embeddings
    open_ai_client = OpenAI()
    embeddings = generate_embeddings_batch(open_ai_client, embedding_texts)

    top_results = {}
    for name, embedding in zip(names, embeddings):
        pipeline = [
        {
            "$vectorSearch": {
                "queryVector": embedding,
                "path": "embedding",
                "numCandidates": 100,
                "limit": 3,
                "index": "vector_index"
            }
        },
        {
            "$project": {"embedding": 0,
                        "openai_error": 0,
                        "score": {"$meta": "vectorSearchScore"}
                        }
            }
    ]

        results = list(collection.aggregate(pipeline))
        top_results[name] = results

    # Choose best option per ingredient using AI
    selections = choose_best_pantry_check(top_results, recipe_response['name'])
    
    # Create a lookup dictionary for easy access
    selection_lookup = {sel['ingredient']: sel for sel in selections}
    
    # Update top_results with selected products and add pantry flag
    for name, result_list in top_results.items():
        sel = selection_lookup.get(name)
        if sel and sel['selectedIndex'] is not None:
            selected_product = result_list[sel['selectedIndex']]
            selected_product['pantryItem'] = sel['pantryItem']  # Add pantry flag to product
            top_results[name] = selected_product
        else:
            # No suitable match found
            top_results[name] = None
    
    # Update ingredients with product information or None values
    for ingredient in recipe_response['ingredients']:
        name = ingredient['name']
        product = top_results.get(name)
        
        if product is not None:
            ingredient['id'] = product['id']
            ingredient['product_url'] = product['product_url']
            ingredient['priceWithoutDecimal'] = product['priceWithoutDecimal']
            ingredient['product_name'] = product['name']
            ingredient['pantryItem'] = product['pantryItem']
        else:
            # No match found - set all to None
            ingredient['id'] = None
            ingredient['product_url'] = None
            ingredient['priceWithoutDecimal'] = None
            ingredient['product_name'] = None
            ingredient['pantryItem'] = None
        
    return recipe_response

def shorten_urls(links: list[str]):
    links_payload = [{"originalURL": link} for link in links]

    payload = {
        "allowDuplicates": False,
        "domain": "grocerease.short.gy",
        "links": links_payload
    }

    headers = {
        "content-type": "application/json",
        "Authorization": os.getenv("SHORT_IO_KEY")
    }

    url = "https://api.short.io/links/bulk"
    response = requests.post(url, json=payload, headers=headers)

    if response.status_code == 200 or response.status_code == 201:
        shortened_links = {item['originalURL']:item['shortURL'] for item in response.json()}
        return shortened_links
    else:
        return {link: link for link in links} # just return the original links if error

def build_shopping_list(recipe_response):
    
    # Build message string
    title = recipe_response['name']
    ready_in = recipe_response['readyIn']
    servings = recipe_response['servings']

    shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes\n🍴 Servings: {servings}\n\n🛒 *Ingredients:*\n"

    links = [item['product_url'] for item in recipe_response['ingredients']]
    shortened_links = shorten_urls(links)

    pantry_items = []
    for item in recipe_response['ingredients']:
         
        pantry = item['pantryItem']
        if pantry:
            pantry_items.append(item)
            continue
        name = item['name']
        amount = item['amount']
        unit = item['unit']
        
        if isinstance(amount, float) and amount.is_integer():
            amount = int(amount)

        if item.get('id'):
            shopping_list += f"• {amount} {unit} {name}\n"
            product_url = shortened_links.get(item['product_url'], item['product_url'])
            product_name = item['product_name']
            price = item['priceWithoutDecimal']
            
            try:
                price = f"R{float(price)/100:.2f}"  # Format to 2 decimals
            except (ValueError, TypeError):
                price = 'N/A'

            shopping_list += f"    - {product_name} {price}\n({product_url})\n\n"
        else:
            shopping_list += f"• {amount} {unit} {name} (not found in store)\n\n"
            continue

    shopping_list += "\n📦 *Pantry Items:*\n"
    for pantry_item in pantry_items:
        name = pantry_item['name']
        amount = pantry_item['amount']
        unit = pantry_item['unit']
        shopping_list += f"• {amount} {unit} {name}\n"

        if pantry_item.get('id'):
            product_url = shortened_links.get(pantry_item['product_url'], pantry_item['product_url'])
            product_name = pantry_item['product_name']
            price = pantry_item['priceWithoutDecimal']
            
            try:
                price = f"R{float(price)/100:.2f}"  # Format to 2 decimals
            except (ValueError, TypeError):
                price = 'N/A'

            shopping_list += f"    - {product_name} {price}\n({product_url})\n\n"
        else:
            shopping_list += f"• {amount} {unit} {name} (not found in store)\n\n"

    return shopping_list


# --- OpenAI Embedding Helper ---
EMBED_MODEL = "text-embedding-3-small"
def generate_embeddings_batch(open_ai_client, texts: list[str]):
    response = open_ai_client.embeddings.create(
        model="text-embedding-3-small", 
        input=texts
    )
    return [item.embedding for item in response.data]
