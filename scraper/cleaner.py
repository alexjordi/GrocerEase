import json
import os
from google import genai
from google.genai.errors import APIError
from dotenv import load_dotenv
from pymongo.mongo_client import MongoClient
from pymongo.server_api import ServerApi
from pymongo import UpdateOne

load_dotenv()

# --- Configuration ---
INPUT_FILENAME = 'checkers_products.json'
OUTPUT_FILENAME = 'clean_data.json'
MODEL_NAME = 'gemini-2.5-flash' # Using Gemini Flash for speed and efficiency

# Keys to keep during the initial "unimportant stuff" clean up.
# These keys are considered essential before the AI-powered cleaning step.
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

def clean_unimportant_stuff(item):
    """Filters the product dictionary to keep only the most important keys."""
    return {key: item.get(key) for key in KEYS_TO_KEEP if key in item}

def gemini_clean_data(client: genai.Client, item_data: dict, switch: bool) -> dict:
    """
    Uses Gemini Flash to process the product description and extract/clean key facts.
    """

    if not switch:
        return
    # Combine relevant description fields into a single text for the model
    combined_description = f"Name: {item_data.get('name', '')}\n" \
                           f"Description: {item_data.get('description', '')}\n" \
                           f"Long Description: {item_data.get('longDescription', '')}"

    # Prompt the model to perform the cleaning and structured extraction
    prompt = f"""
    You are an expert data cleaner. Your task is to extract and clean key facts from the provided product information.
    Specifically, extract the 'Main Ingredient', 'Key Feature', and create a 'Short Summary' that is clean,
    concise, and HTML-free, and ensure the 'isPorkFree' flag is correctly set.

    Product Information:
    ---
    {combined_description}
    ---

    Respond ONLY with a valid JSON object matching the following schema.
    For 'Main Ingredient' and 'Key Feature', be concise (3-5 words maximum).
    For 'Short Summary', make it a single, clean sentence.

    {{
      "main_ingredient": "...",
      "key_feature": "...",
      "short_summary_clean": "...",
      "is_pork_free": true | false
    }}
    """
    
    # Define the desired output schema using a Pydantic-like structure
    # This helps Gemini return reliable, structured JSON.
    schema = {
        "type": "object",
        "properties": {
            "main_ingredient": {"type": "string", "description": "The primary ingredient of the product."},
            "key_feature": {"type": "string", "description": "The most important feature or benefit."},
            "short_summary_clean": {"type": "string", "description": "A single, clean, HTML-free sentence summary."},
            "is_pork_free": {"type": "boolean", "description": "True if the product is explicitly stated to be pork-free, otherwise false."}
        },
        "required": ["main_ingredient", "key_feature", "short_summary_clean", "is_pork_free"]
    }

    try:
        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": schema,
            },
        )
        
        # The response.text is a JSON string matching the schema
        return json.loads(response.text)

    except APIError as e:
        print(f"⚠️ Gemini API Error for item {item_data.get('id', 'N/A')}: {e}")
        return {"gemini_error": str(e)}
    except json.JSONDecodeError as e:
        print(f"⚠️ Failed to decode JSON from Gemini for item {item_data.get('id', 'N/A')}: {e}")
        print(f"Raw response text: {response.text}")
        return {"gemini_error": "Invalid JSON response from model"}
    except Exception as e:
        print(f"⚠️ An unexpected error occurred: {e}")
        return {"gemini_error": str(e)}

# --- Main Processing Logic ---

def process_product_data():
    """Main function to orchestrate the data cleaning and Gemini call process."""
    
    # 1. Load the input JSON data
    print(f"⏳ Loading data from '{INPUT_FILENAME}'...")
    try:
        with open(INPUT_FILENAME, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, list):
            # Assume it's a single object and wrap it in a list
            data = [data]
        print(f"✅ Loaded {len(data)} items.")
    except json.JSONDecodeError:
        print(f"❌ Error: Input file '{INPUT_FILENAME}' is not a valid JSON file.")
        return

    # Initialize Gemini client
    try:
        client = genai.Client()
    except Exception as e:
        print(f"Details: {e}")
        return

    cleaned_data = []

    # 2. Loop through each item, clean, call Gemini
    print(f"⏳ Starting data processing and cleaning with Gemini Flash...")
    for i, item in enumerate(data):
        # print(f"\n--- Processing Item {i+1}/{len(data)} ---")
        # a. Clean out the unimportant stuff (initial filter)
        initial_clean_item = clean_unimportant_stuff(item)

        # # b. Make a call to Gemini Flash to clean key information
        gemini_results = gemini_clean_data(client, initial_clean_item, switch=False)
        
        # c. Combine initial clean data with AI-cleaned data
        final_clean_item = {**initial_clean_item} #, **gemini_results}
        cleaned_data.append(final_clean_item)        

    distinct = list({d['id']: d for d in cleaned_data}.values())
    # 3. Save to a new JSON file
    print(f"\n⏳ Saving cleaned data to '{OUTPUT_FILENAME}'...")
    try:
        with open(OUTPUT_FILENAME, 'w') as f:
            json.dump(distinct, f, indent=4)
        print(f"✅ Successfully saved {len(cleaned_data)} items to '{OUTPUT_FILENAME}'")
    except Exception as e:
        print(f"❌ Error saving output file: {e}")

    return distinct

if __name__ == "__main__":
    all_products = process_product_data()

    # Connect to MongoDB
    uri = os.getenv("uri")
    client = MongoClient(uri, server_api=ServerApi('1'))

    try:
        client.admin.command('ping')
        print("Pinged your deployment. You successfully connected to MongoDB!")

        # Get collection handle
        collection = client["ProductData"]["Products"]

        # Bulk insert
        if all_products:
            # Upsert each product based on the "id" field
            operations = [
                UpdateOne({"id": product["id"]}, {"$set": product}, upsert=True)
                for product in all_products
            ]
            if operations:
                result = collection.bulk_write(operations)
                print(f"Upserted {result.upserted_count + result.modified_count} products into MongoDB")

    except Exception as e:
        print("Error:", e)