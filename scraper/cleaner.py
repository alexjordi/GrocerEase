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
INPUT_FILENAME = 'jsons/checkers_products_full.json'
OUTPUT_FILENAME = 'jsons/clean_data.json'
MODEL_NAME = 'gpt-4o-mini'
EMBED_MODEL = "text-embedding-3-small"

CATEGORIES = ["Meat","Fresh Vegetables","Fruits","Dairy","Bakery",
              "Frozen","Snacks","Beverages","Pantry","Condiments",
              "Household","Personal Care","Seafood","Pet","Other"]

KEYS_TO_KEEP = ["id","name","displayName","description","shortDescription","longDescription",
                "unitOfMeasure","priceWithoutDecimal","currency","displayCategories",
                "articleNumber","product_url","weightOptions","isStockAvailable"]

# --- Updated schema: added 'synonyms' #
class Product(BaseModel):
    model_config = ConfigDict(extra="forbid")
    embedding_text: str
    category: str
    synonyms: list[str]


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


def openai_clean_data(client: OpenAI, item_data: dict, switch: bool) -> dict:
    """Use OpenAI Responses API to clean product info, add synonyms, and categorise."""
    if not switch:
        return {}

    item = item_data
    categories_str = ", ".join(CATEGORIES)

    instruction = f"""
    You are an expert in retail product data enrichment.
    Your job is to produce structured, high-quality product text for use in text embedding and semantic search.
    The embeddings will be used to match recipe ingredients to supermarket products.
    
    For each product input, generate:
    - 'embedding_text': a single, descriptive sentence combining product name, brand, category, synonyms, and relevant use cases.
      The goal is to make this text maximally informative for vector similarity (e.g. “Beef mince, also known as ground beef or minced beef, used in dishes like bolognese or tacos.”)
    - 'synonyms': a list of 3-7 common alternate names or equivalent search terms for the product (e.g. ["minced beef", "ground beef", "beef mince", "beef mince 500g"]).
    - 'category': choose ONLY one category from this fixed list: {categories_str}
    
    Respond ONLY with a valid JSON object matching this schema.
    """

    try:
        response = client.responses.create(
            model=MODEL_NAME,
            instructions=instruction,
            input=json.dumps(item),
            text={
                "format": {
                    "type": "json_schema",
                    "name": "Product",
                    "strict": True,
                    "schema": schema
                }
            }
        )

        return json.loads(response.output_text)

    except Exception as e:
        print(f"⚠️ OpenAI API Error for item {item_data.get('id', 'N/A')}: {e}")
        return {
            "openai_error": str(e),
            "embedding_text": f"{item.get('name', '')} | {item.get('description', '')}",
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