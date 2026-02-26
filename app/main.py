from fastapi import FastAPI, Request, BackgroundTasks
from fastapi.responses import PlainTextResponse
from pymongo import MongoClient
from pymongo.server_api import ServerApi
import os
import uuid
from datetime import datetime
from .functions.functions import send_message
from .functions.mongo import *
from .functions.messages import *
from .functions.logger import make_logger


def new_request_id() -> str:
    """Generate a short 8-character hex request ID."""
    return uuid.uuid4().hex[:8]

if os.getenv("RENDER") is None:
    from dotenv import load_dotenv
    load_dotenv()


log = make_logger("App Startup")
REQUIRED_ENV_VARS = ["WHATSAPP_TOKEN", "ORDER_WEBHOOK_URL", "WHATSAPP_PHONE_NUMBER_ID", 
                     "uri", "SHORT_IO_KEY", "OPENAI_API_KEY", "MODEL_NAME"]
missing_vars = [var for var in REQUIRED_ENV_VARS if not os.getenv(var)]
if missing_vars:
    error_msg = f"Missing required environment variables: {', '.join(missing_vars)}"
    log.error(error_msg, extra={"request_id": "-"})
    raise RuntimeError(f"Cannot start app. {error_msg}")
else:
    log.info("All required environment variables found ✅", extra={"request_id": "-"})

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
embedding_collection =db_products.get_collection("cachedEmbeddings")


# --- Helper for errors ---
def handle_error(chat_id: str, message: str, request_id: str = "-", exc: Exception = None, reset: bool = True):
    log = make_logger(request_id)
    if exc:
        log.error(f"{message}: {exc}")
    else:
        log.error(message)
    send_message(chat_id, "Oops! Something went wrong. Please try again later.", request_id=request_id)
    if reset:
        reset_user_state(chat_id, users_collection, request_id)

@app.get("/access")
async def check_whatsapp_access():
    request_id = new_request_id()
    log = make_logger(request_id)
    try:
        token = os.getenv("WHATSAPP_TOKEN")
        phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID")

        url = f"https://graph.facebook.com/v17.0/{phone_number_id}"
        headers = {
            "Authorization": f"Bearer {token}"
        }

        response = requests.get(url, headers=headers, timeout=10)

        if response.status_code == 200:
            log.info("WhatsApp access check: valid")
            return {
                "status": "ok",
                "whatsapp_access": "valid",
                "response": response.json(),
                "timestamp": datetime.utcnow().isoformat()
            }
        else:
            log.warning(f"WhatsApp access check: invalid ({response.status_code})")
            return {
                "status": "error",
                "whatsapp_access": "invalid",
                "status_code": response.status_code,
                "response": response.text,
                "timestamp": datetime.utcnow().isoformat()
            }

    except Exception as e:
        log.error(f"Access check failed: {e}")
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

    if mode == "subscribe" and token == VERIFY_TOKEN:
        logger.info("Webhook verified successfully!", extra={"request_id": "-"})
        return PlainTextResponse(content=challenge, status_code=200)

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
    request_id = new_request_id()
    log = make_logger(request_id)
    log.info("Incoming webhook request")

    try:
        update = await req.json()
        value = update["entry"][0]["changes"][0]["value"]
    except Exception as e:
        log.error(f"Invalid WhatsApp payload: {e}")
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
        log.info(f"Received text from {chat_id}: {text}")
    elif msg_type == "interactive":
        interactive = message["interactive"]
        if interactive["type"] == "button_reply":
            text = interactive["button_reply"]["title"]
            reply_id = interactive["button_reply"]["id"]
            log.info(f"Button pressed by {chat_id}: {reply_id} ({text})")
        elif interactive["type"] == "list_reply":
            text = interactive["list_reply"]["title"]
            reply_id = interactive["list_reply"]["id"]
            log.info(f"List item selected by {chat_id}: {reply_id} ({text})")
    elif msg_type == "location":
        location_payload = message["location"]
        log.info(f"Location received from {chat_id}")
    else:
        log.warning(f"Unhandled message type from {chat_id}: {msg_type}")
        return {"ok": True}

    # --- Continue with your state machine logic ---
    user_info = get_user_state(chat_id, users_collection, request_id)
    state = user_info.get("state", "start")
    log.info(f"User {chat_id} state: {state}")

    if text.lower() in ["restart", "🔄 restart"]:
        return restart(chat_id, users_collection, request_id)
        
    # --- State machine ---
    if state == "start":
        return start(chat_id, users_collection, request_id)
    
    elif state == 'processing':
        last_updated = user_info.get("last_updated")
        if last_updated and datetime.utcnow() - last_updated < timedelta(seconds=30):
            log.info(f"User {chat_id} messaged while still processing")
            send_message(chat_id, "⏳ Chef is still busy in the kitchen, we're working on it.", request_id=request_id)
            return {"ok": True}
        else:
            log.warning(f"Processing timed out for {chat_id}, restarting")
            send_message(chat_id, "Sorry, something went wrong, taking you back to the beginning.", request_id=request_id)
            restart(chat_id, users_collection, request_id)
            return {"ok": True}

    elif state == "choose_option":
        if msg_type != "interactive":
            log.warning(f"User {chat_id} sent non-interactive message in choose_option state")
            send_message(chat_id, "Please choose an option by clicking one of the buttons below.", request_id=request_id)
            start(chat_id, users_collection, request_id)
            return {"ok": True}
        return choose_option(chat_id, reply_id, users_collection, request_id)

    elif state == "waiting_for_meal" or state == "waiting_for_inspiration":
        background_tasks.add_task(
            handle_meal_input, 
            chat_id, text, state, 
            users_collection, products_collection, 
            recipes_collection, orders_collection,
            embedding_collection,message_id, request_id
        )
        log.info(f"Background task started for {chat_id} in state {state}")
        return {"status": "ok"}

    elif state == "offer_recipe":
        if msg_type != "interactive":
            log.warning(f"User {chat_id} sent non-interactive message in offer_recipe state")
            send_message(chat_id, "Please choose an option by clicking one of the buttons below.", request_id=request_id)
            start(chat_id, users_collection, request_id)
            return {"ok": True}
        return offer_recipe(chat_id, reply_id, users_collection, recipes_collection, orders_collection, request_id)
    
    elif state == "location_requested":
        if msg_type != "location":
            log.warning(f"User {chat_id} sent non-location message in location_requested state")
            send_message(chat_id, "Please choose an option by clicking one of the buttons below.", request_id=request_id)
            start(chat_id, users_collection, request_id)
            return {"ok": True}
        
        return get_location(chat_id, location_payload, users_collection, orders_collection, request_id)
    
    else:
        log.warning(f"Unknown state '{state}' for user {chat_id}")
        send_message(chat_id, "I'm not sure how we got here! Let's start over 🔄", request_id=request_id)
        reset_user_state(chat_id, users_collection, request_id)

    return {"ok": True}


# --- Health check endpoint ---
@app.get("/status")
async def root():
    return {"status": "Bot is running", "timestamp": datetime.utcnow().isoformat()}


@app.get("/health")
async def health_check():
    request_id = new_request_id()
    log = make_logger(request_id)
    try:
        client.admin.command("ping")
        log.info("Health check: healthy")
        return {"status": "healthy", "database": "connected", "timestamp": datetime.utcnow().isoformat()}
    except Exception as e:
        log.error(f"Health check failed: {e}")
        return {
            "status": "unhealthy",
            "database": "disconnected",
            "error": str(e),
            "timestamp": datetime.utcnow().isoformat(),
        }
