import json
import requests
import urllib.parse
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
from datetime import datetime
import time

def refresh_cookies():
    """Open Selenium, log in manually, save cookies."""
    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()))
    driver.get("https://www.checkers.co.za/")

    print("Please log in manually if required...")
    time.sleep(40)

    cookies = driver.get_cookies()
    with open("checkers_cookies.json", "w") as f:
        json.dump(cookies, f)

    print("✅ Cookies refreshed")
    driver.quit()
    return

def load_cookie_dict():
    with open("checkers_cookies.json", "r") as f:
        selenium_cookies = json.load(f)
    
    epoch = selenium_cookies[0]['expiry']
    now = datetime.now().timestamp()
    
    if epoch < now:
        print("Cookies expired")
        refresh_cookies()
    
    with open("checkers_cookies.json", "r") as f:
        selenium_cookies = json.load(f)
    return {c['name']: c['value'] for c in selenium_cookies}

def build_headers(cookies):
    return {
        "accept": "*/*",
        "accept-encoding": "gzip, deflate, br, zstd",
        "accept-language": "en-US,en;q=0.9",
        "content-type": "application/json",
        "origin": "https://www.checkers.co.za",
        "referer": "https://www.checkers.co.za/search?Search=mince",
        "sec-ch-ua": '"Chromium";v="140", "Not=A?Brand";v="24", "Google Chrome";v="140"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "sec-gpc": "1",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
        "cookie": "; ".join([f"{k}={v}" for k, v in cookies.items()])
    }

def get_recipe(recipe, api_key):
    url = 'https://api.spoonacular.com/recipes/complexSearch'
    params = {'query': recipe, 'number': 1, 'sort': 'meta-score', 'apiKey': api_key}

    response = requests.get(url, params=params).json()
    id = response['results'][0]['id']
    return id

def get_ingredients(id, api_key):
    ingredient_url = f'https://api.spoonacular.com/recipes/{id}/information'
    info_params = {'apiKey': api_key}

    ingredient_response = requests.get(ingredient_url, params=info_params).json()
    ingredients = [ingredient['nameClean'] for ingredient in ingredient_response['extendedIngredients']]
    return ingredients