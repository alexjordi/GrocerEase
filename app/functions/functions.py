import requests
import os
from datetime import datetime
from pydantic import BaseModel, ConfigDict
import json
from openai import OpenAI
from .mongo import check_for_cached_recipe, check_for_cached_embedding
from .logger import make_logger

### Connections ###
def send_message(chat_id: str, text: str, buttons: list[dict] = None, request_id: str = "-"):
    """Send message via WhatsApp Cloud API."""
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


def send_order_webhook(chat_id: str, enriched_response: dict, request_id: str = "-"):
    """Send order webhook to external service"""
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


def get_recipe(recipes_collection, recipe_input, request_id: str = "-"):
    log = make_logger(request_id)

    # First check if we already have the recipe
    recipe = check_for_cached_recipe(recipes_collection, recipe_input, request_id)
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
    client = OpenAI()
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


def get_inspiration(recipe_input, request_id: str = "-"):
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
    client = OpenAI()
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


def choose_best_product(top_results: dict, dish: str, request_id: str = "-") -> list[dict]:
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
                   - pantryItem (bool): Whether the ingredient is a pantry staple
    """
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
        options = [{"displayName": p.get("name", ""), "displayCategories": p.get("displayCategories", [])} for p in products]
        batch_options.append({"ingredient": ingredient, "options": options})

    client = OpenAI()
    MODEL_NAME = os.getenv("MODEL_NAME")

    instruction = f"""
    You are a professional grocery shopper helping a chef prepare {dish}. 
    Your task is to carefully select the best grocery product for each ingredient. Take into account the price and quantity of the options, but prioritize a strong semantic match to the ingredient name and category.

    Rules:
    1. Only choose items that are a clear semantic match to the ingredient.
    2. Reject options that are unrelated or inappropriate (e.g., wrong cut of meat, wrong flavour, wrong category).
    3. If no option is suitable, return null for selectedIndex.

    Process:
    - For each ingredient, look at the provided list of options.
    - Return ONLY the index (0-based) of the selected option, and a boolean value for indicating whether the item is in the pantry list. 
    - Do not return the option itself.
    - Follow the exact JSON schema.

    Example:
    Ingredient: Chicken Breast
    Options: [
      {{"displayName": "Free Range Chicken Fillet 1kg", "displayCategories": ["Meat"]}},
      {{"displayName": "Chicken Wings 1kg", "displayCategories": ["Meat"]}}
    ]
    Answer: {{"ingredient": "Chicken Breast", "selectedIndex": 0}}

    """
    
    log.info(f"Calling OpenAI for pantry/product selection for dish: {dish}")
    response = client.responses.create(
        model=MODEL_NAME,
        temperature=0,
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


def find_checkers_top_product(recipe_response, collection, request_id: str = "-"):
    """
    Query Atlas for each ingredient using Hybrid Search (Vector + Category Filter).
    Returns top candidates to be re-ranked by the next AI step.
    """
    log = make_logger(request_id)
    
    ingredients = recipe_response['ingredients']
    
    # 1. Prepare Embedding Texts
    # If your recipe AI provides a 'quantity' or 'note', append it (e.g., "Beef Mince 500g").
    embedding_inputs = [ing['name'] for ing in ingredients]
    
    # 2. Batch Embeddings
    client = OpenAI()
    log.info(f"Generating embeddings for {len(embedding_inputs)} ingredients")
    
    try:
        embeddings = generate_embeddings_batch(client, embedding_inputs, request_id, embedding_collection=collection)
    except Exception as e:
        log.error(f"Embedding generation failed: {e}")
        return recipe_response # Return early or handle gracefully

    top_results_map = {}

    # 3. Execute Search for each ingredient
    for i, ing in enumerate(ingredients):
        name = ing['name']
        category = ing.get('category') # e.g., "Meat"
        vector = embeddings[name]
        
        # A. Define the Projection
        # We need MORE data for the second AI step (Price, Stock, Description)
        # to make intelligent choices (e.g., picking the cheaper option).
        projection = {
            "name": 1, 
            "priceWithoutDecimal": 1, 
            "product_url": 1,
            "embedding_text": 1,
            "isStockAvailable": 1,
            "pantryItem": 1,
            "score": {"$meta": "vectorSearchScore"}
        }

        # B. Strategy 1: Strict Category Filter (High Precision)
        # Only look for "Beef Mince" inside the "Meat" category.
        pipeline = [
            {
                "$vectorSearch": {
                    "index": "vector_index",
                    "path": "embedding",
                    "queryVector": vector,
                    "numCandidates": 100,
                    "limit": 5,
                    "filter": {
                        "category": {"$eq": category} 
                    }
                }
            },
            {"$project": projection}
        ]

        # Use a try-block for DB operations
        try:
            candidates = list(collection.aggregate(pipeline))
        except Exception as e:
            log.error(f"Vector search failed for {name}: {e}")
            candidates = []

        # C. Strategy 2: Fallback (Broad Search)
        # If strict filtering returns nothing (maybe AI guessed category 'Pantry' 
        # but product is 'Baking'), try again WITHOUT the filter.
        if not candidates and category:
            log.info(f"No results for {name} in category '{category}'. Retrying broadly.")
            fallback_pipeline = [
                {
                    "$vectorSearch": {
                        "index": "vector_index",
                        "path": "embedding",
                        "queryVector": vector,
                        "numCandidates": 100,
                        "limit": 5
                    }
                },
                {"$project": projection}
            ]
            candidates = list(collection.aggregate(fallback_pipeline))

        top_results_map[name] = candidates

    # 4. Re-Ranking (The Second AI Step)
    # Pass the rich candidate list to your selection function
    selections = choose_best_product(top_results_map, recipe_response.get('name', 'Recipe'), request_id)
    
    # Create lookup map
    selection_lookup = {sel['ingredient']: sel for sel in selections}

    # 5. Hydrate the Recipe Response
    for ingredient in recipe_response['ingredients']:
        name = ingredient['name']
        sel = selection_lookup.get(name)
        
        # Default empty values
        ingredient.update({
            'id': None,
            'product_url': None,
            'priceWithoutDecimal': None,
            'product_name': None,
            'pantryItem': False
        })

        if sel and sel.get('selectedIndex') is not None:
            # Get the actual product object from our earlier search results
            candidates = top_results_map.get(name, [])
            if 0 <= sel['selectedIndex'] < len(candidates):
                chosen_product = candidates[sel['selectedIndex']]
                ingredient['id'] = chosen_product.get('id')
                ingredient['product_url'] = chosen_product.get('product_url')
                ingredient['priceWithoutDecimal'] = chosen_product.get('priceWithoutDecimal')
                ingredient['product_name'] = chosen_product.get('name')
                ingredient['pantryItem'] = chosen_product.get('pantryItem', False)

    log.info(f"Product matching complete for {len(ingredients)} ingredients")
    return recipe_response


def shorten_urls(links: list[str], request_id: str = "-"):
    log = make_logger(request_id)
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
        log.info(f"Shortened {len(links)} URLs successfully")
        return shortened_links
    else:
        log.warning(f"URL shortening failed ({response.status_code}), returning original URLs")
        return {link: link for link in links}


def build_shopping_list(recipe_response, request_id: str = "-"):
    
    # Build message string
    title = recipe_response['name']
    ready_in = recipe_response['readyIn']
    servings = recipe_response['servings']

    shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes\n🍴 Servings: {servings}\n\n🛒 *Ingredients:*\n"

    links = [item['product_url'] for item in recipe_response['ingredients']]
    shortened_links = shorten_urls(links, request_id)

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

    return shopping_list


# --- OpenAI Embedding Helper ---
def generate_embeddings_batch(open_ai_client, texts: list[str], request_id: str = "-", embedding_collection=None):
    return_dict = {}
    require_embedding = []
    for item in texts:
        result = check_for_cached_embedding(embedding_collection, item, request_id)
        if result:
            return_dict[item] = result
            # If cached, use the cached embedding instead of generating a new one
        else:
            require_embedding.append(item) 
    if len(require_embedding) == 0:
        return return_dict
    response = open_ai_client.embeddings.create(
        model=os.getenv("EMBED_MODEL"), 
        input=require_embedding
    )
    for i,item in enumerate(response):
        return_dict[require_embedding[i]]= response.data[i].embedding
        embedding_collection.insert_one({
        "saved_at": datetime.utcnow(),
        "name": require_embedding[i],
        "embedding": response.data[i].embedding
        })
    return return_dict
 
