import json
import os
from openai import OpenAI
from dotenv import load_dotenv
from pymongo.mongo_client import MongoClient
from pymongo.server_api import ServerApi
from pymongo import UpdateOne
from pydantic import BaseModel, ConfigDict

load_dotenv()

# --- Configuration ---
INPUT_FILENAME = 'checkers_products_full.json'
OUTPUT_FILENAME = 'clean_data.json'
MODEL_NAME = 'gpt-5-nano'
EMBED_MODEL = "text-embedding-3-small"

CATEGORIES = [
    "Meat",
    "Fresh Vegetables",
    "Fruits",
    "Dairy",
    "Bakery",
    "Frozen",
    "Snacks",
    "Beverages",
    "Pantry",
    "Condiments",
    "Household",
    "Personal Care",
    "Seafood",
    "Pet",
    "Other"
]

KEYS_TO_KEEP = [
    "id",
    "name",
    "displayName",
    "description",
    "shortDescription",
    "longDescription",
    "unitOfMeasure",
    "priceWithoutDecimal",
    "currency",
    "displayCategories",
    "articleNumber",
    "product_url",
    "weightOptions",
    "isStockAvailable"
]

class Product(BaseModel):
    model_config = ConfigDict(extra="forbid")
    short_summary_clean: str
    is_pork_free: bool
    category: str

schema = Product.model_json_schema()

def clean_unimportant_stuff(item):
    """Keep only important product keys."""
    return {key: item.get(key) for key in KEYS_TO_KEEP if key in item}


def openai_clean_data(client: OpenAI, item_data: dict, switch: bool) -> dict:
    """Use OpenAI Responses API to clean product info and categorise."""
    if not switch:
        return {}

    combined_description = f"Name: {item_data.get('name', '')}\n" \
                           f"Description: {item_data.get('description', '')}\n"

    categories_str = ", ".join(CATEGORIES)

    instruction = f"""
    You are an expert product data cleaner. Extract the following from the product info:
    - 'short_summary_clean' (single clean sentence, HTML-free)
    - 'is_pork_free' (true/false)
    - 'category' (choose ONLY one from this fixed list: {categories_str})

    Respond ONLY with a valid JSON object.
    """

    try:
        response = client.responses.create(
            model=MODEL_NAME,
            instructions=instruction,
            input=json.dumps(combined_description),
            text={"format": {"type": "json_schema",
                  "name": "Product",
                  "strict": True,
                  "schema": schema}
            }
            )

        return json.loads(response.output_text)

    except Exception as e:
        print(f"⚠️ OpenAI API Error for item {item_data.get('id', 'N/A')}: {e}")
        return {"openai_error": str(e)}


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

    # Init OpenAI client
    try:
        client = OpenAI()
    except Exception as e:
        print(f"❌ Failed to init OpenAI client: {e}")
        return

    cleaned_data = []

    print(f"⏳ Processing items with OpenAI...")
    for i, item in enumerate(data):
        print(f"Processing item {i + 1}/{len(data)}: {item.get('name', 'N/A')}")
        initial_clean_item = clean_unimportant_stuff(item)

        # AI cleaning
        openai_results = openai_clean_data(client, initial_clean_item, switch=True)

        # Merge
        final_clean_item = {**initial_clean_item, **openai_results}

        # Generate embedding
        embedding_text = f"{final_clean_item.get('name', '')} " \
                         f"{final_clean_item.get('description', '')} " \
                         f"{final_clean_item.get('short_summary_clean', '')}"
        final_clean_item["embedding"] = generate_embedding(client, embedding_text)

        cleaned_data.append(final_clean_item)

    # Deduplicate by id
    distinct = list({d['id']: d for d in cleaned_data}.values())

    print(f"\n⏳ Saving cleaned data to '{OUTPUT_FILENAME}'...")
    try:
        with open(OUTPUT_FILENAME, 'w') as f:
            json.dump(distinct, f, indent=4)
        print(f"✅ Saved {len(distinct)} items.")
    except Exception as e:
        print(f"❌ Error saving output: {e}")

    return distinct


if __name__ == "__main__":
    all_products = process_product_data()
    # Connect to MongoDB
    uri = os.getenv("uri")
    client = MongoClient(uri, server_api=ServerApi('1'))

    try:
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

    except Exception as e:
        print("❌ MongoDB error:", e)
