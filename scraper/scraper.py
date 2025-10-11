
import os 
import numpy as np
import time
from functions import call_products_api
import json
import re


def main():

    with open('./source.csv', 'r') as f:
        source = f.readlines()

    responses = []
    for search_term in source:
        # time.sleep(np.random.randint(1,6))
        resp = call_products_api(search_term)

        print("Status:", resp.status_code)
        if resp.status_code != 200:
            breakpoint()
        
        responses.append(resp.json())

    all_products = []
    for response in responses:
        items = response['products']
        for i, item in enumerate(items):
            # build product url
            name = re.sub(r'[ /-]+', '-', item['name'].strip()).lower()
            url = f'https://www.checkers.co.za/product/{name}-{item["articleNumber"]}{item["unitOfMeasure"]}'
            url = url.replace("'", "")
            items[i]['product_url'] = url
        all_products.extend(items)   # collect all products

    # Save to json (optional, just for reference)
    with open("checkers_products.json", "w", encoding="utf-8") as f:
        json.dump(all_products, f, ensure_ascii=False, indent=4)

if __name__ == "__main__":
    main()
