import requests
import os
from datetime import datetime
import logging
from pydantic import BaseModel, ConfigDict
import json
from openai import OpenAI
import collections

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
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

def get_recipe(recipe_input):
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

    # choose best option per ingredient - for now just take the first product in the list
    for name, result_list in top_results.items():
        top_results[name] = result_list[0]
    # Rory can play here
    
    for ingredient in recipe_response['ingredients']:
        name = ingredient['name']
        ingredient['id'] = top_results[name]['id']
        ingredient['product_url'] = top_results[name]['product_url']    
        ingredient['priceWithoutDecimal'] = top_results[name]['priceWithoutDecimal']
        ingredient['product_name'] = top_results[name]['name']
        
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
        pantry = item.get('pantryItem')
        if pantry:
            pantry_items.append(pantry_items)
            continue
        name = item['name']
        amount = item['amount']
        unit = item['unit']
        was_found = item.get('was_found', True)
        
        if isinstance(amount, float) and amount.is_integer():
            amount = int(amount)

        if was_found:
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
        shopping_list += f"• {pantry_item}\n"

    return shopping_list


# --- OpenAI Embedding Helper ---
EMBED_MODEL = "text-embedding-3-small"
def generate_embeddings_batch(open_ai_client, texts: list[str]):
    response = open_ai_client.embeddings.create(
        model="text-embedding-3-small", 
        input=texts
    )
    return [item.embedding for item in response.data]
