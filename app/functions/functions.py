import requests


def get_recipe(recipe, api_key):
    url = 'https://api.spoonacular.com/recipes/complexSearch'
    params = {'query': recipe, 
              'number': 1, 
              'sort': 'meta-score',
              'sortDirection':'desc',
              'apiKey': api_key}              

    response = requests.get(url, params=params).json()
    id = response['results'][0]['id']
    return id

def display_shopping_list(id, api_key):
    ingredient_url = f'https://api.spoonacular.com/recipes/{id}/information'
    info_params = {'apiKey': api_key}

    ingredient_response = requests.get(ingredient_url, params=info_params).json()

    ingredients = []
    for item in ingredient_response['extendedIngredients']:
        metric = item.get('measures', {}).get('metric', {})
        amount = metric.get('amount', item['amount'])
        unit = metric.get('unitLong', item['unit'])

        # Convert float to int if whole number
        if isinstance(amount, float) and amount.is_integer():
            amount = int(amount)

        meta_str = f" ({', '.join(item['meta'])})" if item.get('meta') else ""
        ingredients.append(f"• {amount} {unit} {item['name']}{meta_str}")

    # Gather recipe info
    title = ingredient_response['title']
    image = ingredient_response['image']
    ready_in = ingredient_response['readyInMinutes']
    servings = ingredient_response['servings']

    # Build the message string
    shopping_list = f"🍽 *{title}*\n⏱ Ready in: {ready_in} minutes | 🍴 Servings: {servings}\n\n🛒 *Ingredients:*\n"
    shopping_list += "\n".join(ingredients)
    shopping_list += f"\n\n🖼 Image: {image}"
    
    return shopping_list