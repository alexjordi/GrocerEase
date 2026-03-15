import requests
import os
from datetime import datetime
from pydantic import BaseModel, ConfigDict
import json
from openai import OpenAI
from .mongo import check_for_cached_recipe, check_for_cached_embedding
from .logger import make_logger

### Connections ###
def send_message(chat_id: str, text: str, buttons: list[dict] = None, ctx: dict = None):
    """Send message via WhatsApp Cloud API."""
    request_id = ctx.get("request_id", "-") if ctx else "-"
    log = make_logger(request_id)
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
        log.info(f"Sent message to {chat_id}: {response.status_code}")
    except Exception as e:
        log.error(f"Error sending message to {chat_id}: {e}")


def send_order_webhook(chat_id: str, enriched_response: dict, ctx: dict):
    """Send order webhook to external service"""
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    webhook_url = os.getenv("ORDER_WEBHOOK_URL")
    
    if not webhook_url:
        log.error("ORDER_WEBHOOK_URL not configured")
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
        log.info(f"Order webhook sent successfully for chat_id {chat_id}")
    except requests.exceptions.RequestException as e:
        log.error(f"Failed to send order webhook for chat_id {chat_id}: {e}")
        raise
             
    except Exception as e:
        log.error(f"Unhandled error processing update: {e}")
        return {"ok": False, "error": str(e)}

    return {"ok": True}


def get_recipe(recipe_input, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)

    # First check if we already have the recipe
    recipe = check_for_cached_recipe(recipe_input, ctx)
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

    log.info(f"Calling OpenAI for recipe: {recipe_input}")
    client = ctx["openai"]
    MODEL_NAME = os.getenv("MODEL_NAME")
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


def get_inspiration(recipe_input, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)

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

    log.info(f"Calling OpenAI for inspiration with ingredients: {recipe_input}")
    client = ctx["openai"]
    MODEL_NAME = os.getenv("MODEL_NAME")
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


def choose_best_product(top_results: dict, dish: str, ctx: dict) -> list[dict]:
    """
    Use AI to select the best matching grocery product for each ingredient.
    
    Args:
        top_results (dict): Maps ingredient names to lists of product options. Each product must 
                           have 'displayName' and 'displayCategories' keys.
        dish (str): Name of the dish being prepared (provides context for matching).
    
    Returns:
        list[dict]: Selections with keys:
                   - ingredient (str): Ingredient name
                   - selectedIndex (int | None): Index of selected product, or None if no match
    """
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)

    class Selection(BaseModel):
        model_config = ConfigDict(extra="forbid")
        ingredient: str
        selectedIndex: int | None

    class BatchSelection(BaseModel):
        model_config = ConfigDict(extra="forbid")
        selections: list[Selection]

    schema = BatchSelection.model_json_schema()

    batch_options = []
    for ingredient, products in top_results.items():
        options = [{"name": p["name"], "category": p["category"], "price": p["priceWithoutDecimal"]} for p in products['candidates']]
        batch_options.append({"ingredient": ingredient, "options": options, "quantity_needed": products['quantity_needed']})

    client = ctx["openai"]
    MODEL_NAME = os.getenv("MODEL_NAME")

    instruction = f"""
    You are a professional grocery shopper helping a chef choose ingredients to cook {dish}. 
    Your task is to carefully select the best product from the store for each ingredient required by the recipe.

    Rules:
    1. Only choose items that are a clear semantic match to the ingredient.
    2. Reject options that are unrelated or inappropriate (e.g., wrong cut of meat, wrong flavour, wrong category).
    3. If no option is suitable, return null for selectedIndex.
    4. If there are multiple choices, optimise your selection based on price and quantity needed.

    Process:
    - For each ingredient, look at the provided list of options.
    - Return ONLY the index (0-based) of the selected option.
    - Do not return the option itself.
    - Follow the exact JSON schema.

    Example:
    {{"ingredient": "Chicken Breast",
     "options: [
      {{"name": "Free Range Chicken Fillet 1kg", "category": "Meat"}},
      {{"displayName": "Chicken Wings 1kg", "displayCategories": "Meat"}}
    ]}}"
    Answer: {{"ingredient": "Chicken Breast", "selectedIndex": 0}}

    """
    
    log.info(f"Calling OpenAI for product selection for dish: {dish}")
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
    log.info(f"Product selection complete.")
    return batch_response["selections"]


def find_checkers_top_product(recipe_response, ctx: dict):
    """Query Atlas for each ingredient, return only the top product based on boosted name/category match."""
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    ingredients = recipe_response['ingredients']
    # batch embeddings
    log.info(f"Getting embeddings for ingredients.")
    embeddings = generate_embeddings_batch(ingredients, ctx)
    log.info(f"Got embeddings for ingredients.")
    projection = {
        "name": 1, 
        "priceWithoutDecimal": 1, 
        "product_url": 1,
        "embedding_text": 1,
        "isStockAvailable": 1,
        "category": 1,
        "pantryItem": 1,
        "id": 1
    }

    top_results = {}
    for ingredient in ingredients:
        name = ingredient["name"] 
        log.info(f"Querying product database for ingredient: {name}")
        vector = embeddings[name]
        category = ingredient["category"]
        pipeline = [
            {
                "$vectorSearch": {
                    "index": "vector_index",
                    "path": "embedding",
                    "queryVector": vector,
                    "numCandidates": 100,
                    "limit": 5,
                    "filter": {
                        "category": {"$eq": category},
                        "isStockAvailable": {"$eq": True} 
                    }
                }
            },
            {"$project": projection}
        ]

        product_collection = ctx["products"]
        candidates = list(product_collection.aggregate(pipeline))
        log.info(f"Found {len(candidates)} candidates for ingredient: {name}")

        # If the search doesn't return any good matches in the category, broaden the search
        if len(candidates) < 3:
            log.info(f"Limited results for {name} in category '{category}'. Retrying broadly.")
            fallback_pipeline = [
                {
                    "$vectorSearch": {
                        "index": "vector_index",
                        "path": "embedding",
                        "queryVector": vector,
                        "numCandidates": 100,
                        "limit": 5,
                        "filter": {
                            "isStockAvailable": {"$eq": True} 
                        }
                    }
                },
                {"$project": projection}
            ]
            candidates = list(product_collection.aggregate(fallback_pipeline))
            log.info(f"Found {len(candidates)} candidates for ingredient: {name}")
        top_results[name] = {}
        top_results[name]['candidates'] = candidates
        top_results[name]['quantity_needed'] = f"{ingredient['amount']} {ingredient['unit']}"

    # Choose best option per ingredient using AI
    selections = choose_best_product(top_results, recipe_response['name'], ctx)
    # Create a lookup dictionary for easy access
    selection_lookup = {sel['ingredient']: sel for sel in selections}
    
    # Update top_results with selected products
    for name, result_list in top_results.items():
        sel = selection_lookup.get(name)
        if sel and sel['selectedIndex'] is not None:
            selected_product = result_list['candidates'][sel['selectedIndex']]
            top_results[name] = selected_product
        else:
            top_results[name] = None
    
    # Update ingredients with product information or None values
    price = 0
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
            ingredient['id'] = None
            ingredient['product_url'] = None
            ingredient['priceWithoutDecimal'] = None
            ingredient['product_name'] = None
            ingredient['pantryItem'] = None

        if ingredient['priceWithoutDecimal']: 
            try:
                price += ingredient['priceWithoutDecimal']/100
            except (ValueError, TypeError):
                pass

    recipe_response["price"] = price    
    log.info(f"Product matching complete for {len(ingredients)} ingredients")
    return recipe_response


def shorten_urls(links: list[str], ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    links_payload = [{"originalURL": link} for link in links if link]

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
        log.info(f"Shortened {len(shortened_links)} URLs successfully")
        return shortened_links
    else:
        log.warning(f"URL shortening failed ({response.text}), returning original URLs")
        return {link: link for link in links}


def build_shopping_list(recipe_response, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    log.info(f"Building shopping list.")
    # Build message string
    title = recipe_response['name']
    ready_in = recipe_response['readyIn']
    servings = recipe_response['servings']
    price = recipe_response['price']

    if price > 0:
        shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes\n🍴 Servings: {servings}\n💰Price: R{price:.2f}\n\n🛒 *Ingredients:*\n"
    else:
        shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes\n🍴 Servings: {servings}\n\n🛒 *Ingredients:*\n"

    links = [item['product_url'] for item in recipe_response['ingredients']]
    shortened_links = shorten_urls(links, ctx)

    pantry_items = []
    for item in recipe_response['ingredients']:
        if item['pantryItem']:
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
                price = f"R{float(price)/100:.2f}"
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
                price = f"R{float(price)/100:.2f}"
            except (ValueError, TypeError):
                price = 'N/A'

            shopping_list += f"    - {product_name} {price}\n({product_url})\n\n"
        else:
            shopping_list += f"• {amount} {unit} {name} (not found in store)\n\n"
    log.info(f"Shopping list built")
    return shopping_list


# --- OpenAI Embedding Helper ---
def generate_embeddings_batch(ingredients, ctx: dict):
    request_id = ctx.get("request_id", "-")
    log = make_logger(request_id)
    return_dict = {}
    require_embedding = []
    for ingredient in ingredients:
        ingredient_name = ingredient["name"]
        result = check_for_cached_embedding(ingredient_name, ctx)
        if result:
            log.info(f"Found cached embedding for ingredient: {ingredient_name}")
            return_dict[ingredient_name] = result
            # If cached, use the cached embedding instead of generating a new one
        else:
            require_embedding.append(ingredient_name) 
    if len(require_embedding) == 0:
        return return_dict
   
    log.info(f"Generating {len(require_embedding)} new embeddings.")
    response = ctx["openai"].embeddings.create(
        model=os.getenv("EMBED_MODEL"), 
        input=require_embedding
    )
    for i, item in enumerate(response.data):
        return_dict[require_embedding[i]] = item.embedding
        ctx["embeddings"].insert_one({
            "saved_at": datetime.utcnow(),
            "name": require_embedding[i],
            "embedding": item.embedding
            })
    log.info(f"New embeddings generated and uploaded to DB.")
    return return_dict