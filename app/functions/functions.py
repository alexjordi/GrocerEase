import requests
import os
import logging
from pydantic import BaseModel, ConfigDict
import json
from openai import OpenAI

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)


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

def find_checkers_top_product(ingredients, collection):
    """Query Atlas for each ingredient, return only the top product based on boosted name/category match."""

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

    # breakpoint()
    return top_results

def display_shopping_list(recipe_response, collection):

    # Get top product from Checkers DB
    checkers_results = find_checkers_top_product(recipe_response['ingredients'], collection)
     # checkers_results will instead return multiple products per ingredient, and we can choose the best one based on price/brand/other criteria
    # 
    # {
    # "Beef mince": [ {...}, {...}, {...}, {...}, {...} ],
    # "ground beef": [ {...}, {...}, {...}, {...}, {...} ],
    # "Chicken Breast": [ {...}, ... ],
    # ...
    # }
    # Rory's function to choose the right product from the database, ideally done as a batch job for time efficiency

    # ingredients = select_best_products(checkers_results)
   
    # Build message string
    title = recipe_response['name']
    ready_in = recipe_response['readyIn']
    servings = recipe_response['servings']

    shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes | 🍴 Servings: {servings}\n\n🛒 *Ingredients & Top Products:*\n"

    for item in recipe_response['ingredients']: 
        name = item['name']
        amount = item['amount']
        unit = item['unit']
        if isinstance(amount, float) and amount.is_integer():
            amount = int(amount)

        shopping_list += f"• {amount} {unit} {name}\n"

        top_product = checkers_results.get(name) #Update this to use the best product selection logic
        top_product = top_product[0] # for now just take the first product in the list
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

    return shopping_list


# --- OpenAI Embedding Helper ---
EMBED_MODEL = "text-embedding-3-small"
def generate_embeddings_batch(open_ai_client, texts: list[str]):
    response = open_ai_client.embeddings.create(
        model="text-embedding-3-small", 
        input=texts
    )
    return [item.embedding for item in response.data]
