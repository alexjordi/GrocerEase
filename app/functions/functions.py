import requests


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