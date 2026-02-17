from fastapi import FastAPI, Request, BackgroundTasks
from fastapi.responses import PlainTextResponse
from pymongo import MongoClient
from pymongo.server_api import ServerApi
import os
import time
import logging
import uuid
from datetime import datetime
from .functions.functions import send_message
from .functions.mongo import *
from .functions.messages import *

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

if os.getenv("RENDER") is None:
    from dotenv import load_dotenv
    load_dotenv()

REQUIRED_ENV_VARS = ["WHATSAPP_TOKEN", "ORDER_WEBHOOK_URL", "WHATSAPP_PHONE_NUMBER_ID", "uri", "SHORT_IO_KEY", "OPENAI_API_KEY"]
missing_vars = [var for var in REQUIRED_ENV_VARS if not os.getenv(var)]
if missing_vars:
    error_msg = f"Missing required environment variables: {', '.join(missing_vars)}"
    logger.error(error_msg)
    raise RuntimeError(f"Cannot start app. {error_msg}")
else:
    logger.info("All required environment variables found ✅")

app = FastAPI()

# --- MongoDB setup ---
MONGO_URI = os.getenv("uri")
VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "x")
client = MongoClient(MONGO_URI, server_api=ServerApi('1'))
db_users = client.get_database("Users")
users_collection = db_users.get_collection("userStates")
db_products = client.get_database("ProductData")
products_collection = db_products.get_collection("Products")
recipes_collection = db_users.get_collection("Recipes")
orders_collection = db_users.get_collection("Orders")


# --- Helper for errors ---
def handle_error(chat_id: str, message: str, exc: Exception = None, reset: bool = True):
    if exc:
        logger.error(f"{message}: {exc}")
    else:
        logger.error(message)
    send_message(chat_id, "Oops! Something went wrong. Please try again later.")
    if reset:
        reset_user_state(chat_id, users_collection)

@app.get("/access")
async def check_whatsapp_access():
    try:
        token = os.getenv("WHATSAPP_TOKEN")
        phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID")

        url = f"https://graph.facebook.com/v17.0/{phone_number_id}"
        headers = {
            "Authorization": f"Bearer {token}"
        }

        response = requests.get(url, headers=headers, timeout=10)

        if response.status_code == 200:
            return {
                "status": "ok",
                "whatsapp_access": "valid",
                "response": response.json(),
                "timestamp": datetime.utcnow().isoformat()
            }
        else:
            return {
                "status": "error",
                "whatsapp_access": "invalid",
                "status_code": response.status_code,
                "response": response.text,
                "timestamp": datetime.utcnow().isoformat()
            }

    except Exception as e:
        logger.error(f"Access check failed: {e}")
        return {
            "status": "error",
            "whatsapp_access": "failed",
            "error": str(e),
            "timestamp": datetime.utcnow().isoformat()
        }


@app.get("/")
async def verify_webhook(request: Request):
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    # --- Verification challenge stays exactly the same ---
    if mode == "subscribe" and token == VERIFY_TOKEN:
        print("✅ Webhook verified successfully!")
        return PlainTextResponse(content=challenge, status_code=200)

    # --- Normal browser GET: return status message ---
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    msg = f"""
Server online 🚀  
Time: {now}

                     `. ___
                    __,' __`.                _..----....____
        __...--.'``;.   ,.   ;``--..__     .'    ,-._    _.-'
  _..-''-------'   `'   `'   `'     O ``-''._   (,;') _,'
,'________________                          \`-._`-','
 `._              ```````````------...___   '-.._'-:
    ```--.._      ,.                     ````--...__\-.
            `.--. `-`                       ____    |  |`
              `. `.                       ,'`````.  ;  ;`
                `._`.        __________   `.      \'__/`
                   `-:._____/______/___/____`.     \  `
                               |       `._    `.    \
                               `._________`-.   `.   `.___
                                             SSt  `------'`

Have a lovely day, Overlord 😄
"""
    return PlainTextResponse(content=msg, status_code=200)


# --- Webhook endpoint ---
@app.post("/")
async def whatsapp_webhook(req: Request, background_tasks: BackgroundTasks):
    request_id = uuid.uuid4()
    logger.info(f"Request: {request_id}")
    try:
        update = await req.json()
        value = update["entry"][0]["changes"][0]["value"]
    except Exception as e:
        logger.error(f"Request: {request_id}.Invalid WhatsApp payload: {e}")
        return {"ok": False}

    if "messages" not in value:
        return {"ok": True}

    message = value["messages"][0]
    chat_id = message["from"]
    message_id = message["id"]

    # Detect message type (text or button reply)
    msg_type = message.get("type")
    text = ""
    reply_id = ""

    if msg_type == "text":
        text = message["text"]["body"].strip()
        logger.info(f"Request: {request_id}. Received from {chat_id}: {text}")
    elif msg_type == "interactive":
        interactive = message["interactive"]
        if interactive["type"] == "button_reply":
            text = interactive["button_reply"]["title"]
            reply_id = interactive["button_reply"]["id"]
            logger.info(f"Request: {request_id}. Button pressed: {reply_id} ({text})")
        elif interactive["type"] == "list_reply":
            text = interactive["list_reply"]["title"]
            reply_id = interactive["list_reply"]["id"]
            logger.info(f"Request: {request_id}. List item selected: {reply_id} ({text})")
    elif msg_type == "location":
        location_payload = message["location"]
    else:
        logger.warning(f"Request: {request_id}. Unhandled message type: {msg_type}")
        return {"ok": True}

    # --- Continue with your state machine logic ---
    user_info = get_user_state(chat_id, users_collection)
    state = user_info.get("state", "start")

    if text.lower() in ["restart", "🔄 restart"]:
        return restart(chat_id, users_collection)
        
    # --- State machine ---
    if state == "start":
        return start(chat_id, users_collection)
    
    elif state == 'processing':
        last_updated = user_info.get("last_updated")
        if last_updated and datetime.utcnow() - last_updated < timedelta(seconds=30):
            while state == 'processing':
                logger.info(f"Request: {request_id}. WhatsApp request is in jail.")
                logger.info(value)
                time.sleep(2)
                user_info = get_user_state(chat_id, users_collection)
                state = user_info.get("state")
            return {"ok": True}
        else:
            send_message(chat_id, "Sorry, something went wrong, taking you back to the beginning.")
            restart(chat_id, users_collection)
            return {"ok": True}

    elif state == "choose_option":
        if msg_type != "interactive":
            send_message(chat_id, "Please choose an option by clicking one of the buttons below.")
            start(chat_id, users_collection)
            return {"ok": True}
        return choose_option(chat_id, reply_id, users_collection)

    elif state == "waiting_for_meal" or state == "waiting_for_inspiration":
        background_tasks.add_task(
            handle_meal_input, 
            chat_id, text, state, 
            users_collection, products_collection, 
            recipes_collection, orders_collection, 
            message_id
        )
        logger.info("Background task started")
        # 2. Immediately return a 200 OK to stop WhatsApp from retrying
        return {"status": "ok"}

    elif state == "offer_recipe":
        if msg_type != "interactive":
            send_message(chat_id, "Please choose an option by clicking one of the buttons below.")
            start(chat_id, users_collection)
            return {"ok": True}
        return offer_recipe(chat_id, reply_id, users_collection, recipes_collection, orders_collection)
    
    elif state == "location_requested":
        if msg_type != "location":
            send_message(chat_id, "Please choose an option by clicking one of the buttons below.")
            start(chat_id, users_collection)
            return {"ok": True}
        
        return get_location(chat_id, location_payload, users_collection, orders_collection)
    
    
    else:
        send_message(chat_id, "I'm not sure how we got here! Let's start over 🔄")
        reset_user_state(chat_id, users_collection)

    return {"ok": True}



# --- Health check endpoint ---
@app.get("/status")
async def root():
    return {"status": "Bot is running", "timestamp": datetime.utcnow().isoformat()}


@app.get("/health")
async def health_check():
    try:
        client.admin.command("ping")
        return {"status": "healthy", "database": "connected", "timestamp": datetime.utcnow().isoformat()}
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return {
            "status": "unhealthy",
            "database": "disconnected",
            "error": str(e),
            "timestamp": datetime.utcnow().isoformat(),
        }
