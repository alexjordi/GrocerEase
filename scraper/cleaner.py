import json
import os
from openai import OpenAI
from dotenv import load_dotenv
from pymongo.mongo_client import MongoClient
from pymongo.server_api import ServerApi
from pymongo import UpdateOne
from pydantic import BaseModel, ConfigDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm

load_dotenv()

# --- Configuration ---
INPUT_FILENAME = 'jsons/checkers_products.json'
OUTPUT_FILENAME = 'jsons/clean_data.json'
MODEL_NAME = 'gpt-5-mini'
EMBED_MODEL = "text-embedding-3-small"

CATEGORIES = ["Meat","Fresh Vegetables","Fruits","Dairy","Bakery",
              "Frozen","Snacks","Beverages","Pantry","Condiments",
              "Household","Personal Care","Seafood","Pet","Other"]

KEYS_TO_KEEP = ["id","name","displayName","description","shortDescription","longDescription",
                "unitOfMeasure","priceWithoutDecimal","currency","displayCategories",
                "articleNumber","product_url","weightOptions","isStockAvailable"]

class Product(BaseModel):
    model_config = ConfigDict(extra="forbid")
    embedding_text: str
    category: str
    synonyms: list[str]
    pantryItem: bool


schema = Product.model_json_schema()


def clean_unimportant_stuff(item):
    """Keep only important product keys."""
    return {key: item.get(key) for key in KEYS_TO_KEEP if key in item}


def process_item(item, client):
    """Process and enrich each product item."""
    initial_clean_item = clean_unimportant_stuff(item)

    # AI cleaning & synonym enrichment
    openai_results = openai_clean_data(client, initial_clean_item, switch=True)

    # Merge outputs
    final_clean_item = {**initial_clean_item, **openai_results}

    # Generate embedding
    embedding_text = final_clean_item['embedding_text']
    final_clean_item["embedding"] = generate_embedding(client, embedding_text)

    return final_clean_item


# --- Few-shot example used in the prompt ---
FEW_SHOT_INPUT = {
    "name": "Chicken Breast Fillets 500g",
    "displayName": "Chicken Breast Fillets 500g",
    "description": "Fresh skinless chicken breast fillets. Great for grilling, baking or stir frying.",
    "shortDescription": "Fresh skinless chicken breast fillets 500g",
    "displayCategories": ["Meat & Poultry", "Chicken"],
    "unitOfMeasure": "each",
    "weightOptions": ["500g", "1kg"]
}

FEW_SHOT_OUTPUT = {
    "embedding_text": (
        "Chicken breast, also known as chicken breast fillet or skinless chicken breast. "
        "Fresh boneless chicken, 500g. Used in stir fry, grilling, baking, curries, salads, sandwiches. "
    ),
    "synonyms": [
        "chicken breast", "chicken fillet", "skinless chicken breast",
        "boneless chicken", "chicken breast fillet", "chicken pieces"
    ],
    "category": "Meat",
    "pantryItem": False
}


def openai_clean_data(client: OpenAI, item_data: dict, switch: bool) -> dict:
    """
    Use the OpenAI Responses API to enrich product data for semantic search.

    Generates:
      - embedding_text: keyword-dense text optimised for ingredient query matching
      - synonyms:       alternate names a shopper might search
      - category:       single label from CATEGORIES

    Args:
        client:    Authenticated OpenAI client.
        item_data: Raw product dict containing fields from KEYS_TO_KEEP.
        switch:    Feature flag — returns {} immediately if False.

    Returns:
        Enriched dict with embedding_text, synonyms, and category.
        On API failure, returns a best-effort fallback with an openai_error key.
    """
    if not switch:
        return {}

    categories_str = ", ".join(CATEGORIES)

    # Strip fields that add noise without helping enrichment (price, stock, URLs, etc.)
    ENRICHMENT_FIELDS = [
        "name", "displayName", "description",
        "shortDescription", "longDescription",
        "displayCategories", "unitOfMeasure", "weightOptions"
    ]
    payload = {k: item_data[k] for k in ENRICHMENT_FIELDS if item_data.get(k)}

    instruction = f"""
    You are a retail data enrichment expert. Your output will be used to generate text embeddings
    for matching recipe ingredients to supermarket products via semantic search.

    Users search with short ingredient queries like:
    "carrots", "chicken breast", "minced beef", "whole milk", "cheddar"

    Your job is to produce output that scores high similarity against these short queries.

    ━━━ RULES ━━━

    embedding_text:
    - Lead with the CORE INGREDIENT NAME — not the brand, not the weight
    - Immediately list all common synonyms and alternate names
    - Include relevant cooking contexts or dish names (bolognese, stir fry, etc.)
    - Stay under 60 words — dense and keyword-rich, NOT a fluent essay
    - Never start with the brand name

    synonyms:
    - 3-7 terms a shopper might actually type
    - Cover: singular/plural, regional variants, preparation styles, colloquial names
    - Do NOT repeat the exact displayName

    category:
    - Choose exactly ONE from this list: {categories_str}
    - Never invent a new category

    pantryItem:
        - true if this is a non-perishable item that could be stored in a pantry (e.g. canned tomatoes, pasta, spices)
        - false for fresh produce, meat, dairy, and other perishables

    ━━━ EXAMPLE ━━━

    Input:
    {json.dumps(FEW_SHOT_INPUT, indent=2)}

    Output:
    {json.dumps(FEW_SHOT_OUTPUT, indent=2)}

    ━━━ YOUR TASK ━━━

    Apply the same logic to the product provided in the user message.
    Respond ONLY with a valid JSON object. No explanation, no markdown fences.
    """

    try:
        response = client.responses.create(
            model=MODEL_NAME,
            instructions=instruction,
            input=json.dumps(payload),
            text={
                "format": {
                    "type": "json_schema",
                    "name": "Product",
                    "strict": True,
                    "schema": schema
                }
            }
        )

        result = json.loads(response.output_text)

        # Safety net: ensure the core ingredient name leads the embedding text.
        # The model can drift toward leading with brand/weight — this corrects it.
        core_name = (item_data.get("displayName") or item_data.get("name", "")).strip()
        embedding_text = result.get("embedding_text", "")
        if core_name and not embedding_text.lower().startswith(core_name.lower()):
            result["embedding_text"] = f"{core_name}. {embedding_text}"

        return result

    except Exception as e:
        product_id = item_data.get("id", "N/A")
        print(f"⚠️ OpenAI API error for product {product_id}: {e}")

        # Fallback: build a plain embedding text from raw fields so the product
        # is still embeddable, just with lower recall quality.
        fallback_name = (item_data.get("displayName") or item_data.get("name", "")).strip()
        fallback_desc = (item_data.get("shortDescription") or item_data.get("description", "")).strip()
        fallback_text = f"{fallback_name} {fallback_desc}".strip()

        return {
            "openai_error": str(e),
            "embedding_text": fallback_text,
            "category": "Other",
            "synonyms": []
        }


def generate_embedding(client: OpenAI, text: str):
    """Generate vector embedding for semantic search."""
    try:
        response = client.embeddings.create(
            model=EMBED_MODEL,
            input=text
        )
        return response.data[0].embedding
    except Exception as e:
        print(f"⚠️ Embedding error: {e}")
        return []


def process_product_data():
    """Main orchestrator for cleaning and embedding."""
    print(f"⏳ Loading data from '{INPUT_FILENAME}'...")
    with open(INPUT_FILENAME, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, list):
        data = [data]
    print(f"✅ Loaded {len(data)} items.")

    data = list({d['id']: d for d in data}.values())
    print(f"✅ Cleaned to {len(data)} items.")

    # data = data[0:100]  # limit for testing

    client = OpenAI()

    cleaned_data = []
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(process_item, item, client) for item in data]
        # tqdm progress bar for completion tracking
        for f in tqdm(as_completed(futures), total=len(futures), desc="🧠 Cleaning & Embedding", ncols=90):
            cleaned_data.append(f.result())

    print(f"\n⏳ Saving cleaned data to '{OUTPUT_FILENAME}'...")
    with open(OUTPUT_FILENAME, 'w') as f:
        json.dump(cleaned_data, f, indent=4)
    print(f"✅ Saved {len(cleaned_data)} items.")

    return cleaned_data


if __name__ == "__main__":
    all_products = process_product_data()

    uri = os.getenv("uri")
    client = MongoClient(uri, server_api=ServerApi('1'))

    client.admin.command('ping')
    print("✅ Connected to MongoDB!")

    collection = client["ProductData"]["Products"]

    if all_products:
        operations = [
            UpdateOne({"id": product["id"]}, {"$set": product}, upsert=True)
            for product in all_products
        ]
        if operations:
            result = collection.bulk_write(operations)
            print(f"✅ Upserted {result.upserted_count + result.modified_count} products into MongoDB")