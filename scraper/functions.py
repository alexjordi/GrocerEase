from curl_cffi import requests
import urllib.parse
import json
import os
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
import time

COOKIE_FILE = "checkers_cookies.json"

def refresh_cookies():
    """Open Selenium, log in manually, save cookies."""
    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()))
    driver.get("https://www.checkers.co.za/")

    print("Please log in manually if required...")
    import time; time.sleep(40)

    cookies = driver.get_cookies()
    import json
    with open("checkers_cookies.json", "w") as f:
        json.dump(cookies, f)

    print("✅ Cookies refreshed")
    driver.quit()

def load_cookies():
    """Load cookies from file into dict format for requests."""
    if not os.path.exists(COOKIE_FILE):
        refresh_cookies()
    with open(COOKIE_FILE, "r") as f:
        selenium_cookies = json.load(f)
    return {c["name"]: c["value"] for c in selenium_cookies}


def call_products_api(search_term):
    """Make API call using curl_cffi so site thinks it's Chrome browser."""
    cookies = load_cookies()
    raw_store_contexts = cookies.get("storeContexts", "[]")
    decoded_store_contexts = urllib.parse.unquote(raw_store_contexts)

    try:
        store_contexts = json.loads(decoded_store_contexts)
    except json.JSONDecodeError:
        store_contexts = []

    payload = {
        "storeContexts": store_contexts,
        "filterData": {
            "filter": {
                "showAllDisplayVariants": False,
                "showNotRangedProducts": False,
                "productListSource": {"search": f"{search_term}"},
                "paginationOptions": {"page": None, "pageSize": 20},
                "filterOptions": {
                    "filterIds": [],
                    "dealsOnly": False,
                    "brandOptions": [],
                    "departmentOptions": [],
                    "serviceOptions": [],
                    "facetOptions": []
                },
                "sortOptions": None
            },
            "displayOptions": {"includeDisplayCategoryTree": True}
        },
        "forYouBonusBuyIds": [],
        "url": None
    }

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/118.0.0.0 Safari/537.36",
        "Content-Type": "application/json",
        "Accept": "application/json"
    }

    # ⚡ use impersonate="chrome" to mimic real Chrome
    response = requests.post(
        "https://www.checkers.co.za/api/catalogue/get-products-filter",
        headers=headers,
        cookies=cookies,
        json=payload,
        impersonate="chrome"
    )

    if response.status_code in [401, 403]:
        print("⚠️ Session expired, refreshing cookies...")
        refresh_cookies()
        cookies = load_cookies()
        response = requests.post(
            "https://www.checkers.co.za/api/catalogue/get-products-filter",
            headers=headers,
            cookies=cookies,
            json=payload,
            impersonate="chrome"
        )

    return response
