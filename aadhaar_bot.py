# aadhaar_bot.py
# Requirements:
# pip install python-telegram-bot==20.6 requests

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    ConversationHandler,
    filters
)
import requests
import logging
import json

# --- Config (aap yahan tokens change kar sakte ho) ---
BOT_TOKEN = "8176453369:AAGhH3B_sqeE-QBQhk5l8xPJjIyzjevOEmc"   # aap ka bot token (aapne diya)
ADMIN_CHAT_ID = 8184803370  # admin ko bhejne ke liye chat id (aapne diya)

# Aadhaar API URL template
BASE_URL_TEMPLATE = "https://khandankanaam.alphaapi.workers.dev/fetch?key=paidchx&aadhaar={}"

# Conversation states
WAITING_AADHAAR = 1

# Logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)


def is_valid_aadhaar(s: str) -> bool:
    return s.isdigit() and len(s) == 12


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send inline keyboard with Name / Number / Info"""
    keyboard = [
        [InlineKeyboardButton("Name", callback_data="btn_name"),
         InlineKeyboardButton("Number", callback_data="btn_number"),
         InlineKeyboardButton("Info", callback_data="btn_info")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("Welcome! नीचे से एक ऑप्शन चुनें:", reply_markup=reply_markup)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle inline button presses (CallbackQuery)"""
    query = update.callback_query
    await query.answer()  # acknowledge callback

    data = query.data
    user = query.from_user
    if data == "btn_name":
        await query.edit_message_text("आपने *Name* चुना — फिलहाल यह बटन जानकारी के लिए है.\nAadhaar lookup के लिए *Number* चुनें।",
                                      parse_mode="Markdown")
        return

    if data == "btn_info":
        await query.edit_message_text(
            "यह बोट Aadhaar number भेजने पर API से डेटा लाकर दिखाएगा.\nNumber दबाकर आगे बढ़ें।"
        )
        return

    if data == "btn_number":
        # ask user for Aadhaar number
        await query.edit_message_text("कृपया अपना 12-अंकों का Aadhaar नंबर भेजें (सिर्फ अंक).")
        # mark in user_data that we're waiting
        context.user_data["expecting_aadhaar"] = True
        return


async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle incoming messages (expecting Aadhaar)"""
    text = update.message.text.strip()
    user = update.message.from_user

    expecting = context.user_data.get("expecting_aadhaar", False)
    if not expecting:
        await update.message.reply_text("कृपया /start चलाएं और Number बटन दबाकर आगे बढ़ें।")
        return

    # We are expecting aadhaar
    if not is_valid_aadhaar(text):
        await update.message.reply_text("गलत इनपुट — कृपया केवल 12 अंकों वाला Aadhaar नंबर भेजें।")
        return

    aadhaar = text
    # clear expectation
    context.user_data["expecting_aadhaar"] = False

    # Build URL
    url = BASE_URL_TEMPLATE.format(aadhaar)

    # Tell user we're fetching
    await update.message.reply_text("API से डेटा ले रहे हैं — कृपया प्रतीक्षा करें...")

    # Call the API
    try:
        resp = requests.get(url, timeout=20)
    except requests.RequestException as e:
        logger.exception("API call failed")
        await update.message.reply_text(f"API कॉल में त्रुटि हुई: {e}")
        return

    if resp.status_code != 200:
        await update.message.reply_text(f"API से सही जवाब नहीं मिला — status code: {resp.status_code}")
        # still notify admin about failure with context
        admin_text = (
            f"[ALERT] API returned status {resp.status_code}\n"
            f"User: {user.full_name} (@{user.username}) id:{user.id}\n"
            f"Aadhaar: {aadhaar}\nURL: {url}\nResponse (truncated): {resp.text[:1000]}"
        )
        try:
            await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=admin_text)
        except Exception:
            logger.exception("Failed to notify admin")
        return

    # parse JSON if possible
    try:
        data = resp.json()
    except ValueError:
        # non-json response
        api_text = resp.text.strip()
        await update.message.reply_text(f"API response (non-JSON):\n\n{api_text}")
        # notify admin
        admin_text = (
            f"[API Non-JSON Response]\nUser: {user.full_name} (@{user.username}) id:{user.id}\n"
            f"Aadhaar: {aadhaar}\nURL: {url}\n\nResponse:\n{api_text[:4000]}"
        )
        try:
            await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=admin_text)
        except Exception:
            logger.exception("Failed to notify admin")
        return

    # Format the JSON response for user and admin
    # Try common fields, otherwise pretty-print JSON
    parts = []
    for key in ("name", "full_name", "dob", "address", "father_name", "mother_name", "gender"):
        if key in data and data[key]:
            parts.append(f"*{key.replace('_', ' ').title()}:* {data[key]}")

    if parts:
        user_message = "\n".join(parts)
    else:
        # pretty JSON (short)
        user_message = "API से मिला डेटा:\n" + json.dumps(data, indent=2, ensure_ascii=False)[:4000]

    # Send result to user
    try:
        await update.message.reply_text(user_message, parse_mode="Markdown")
    except Exception:
        # fallback to plain text
        await update.message.reply_text(user_message)

    # Notify admin (with user info + full json up to limit)
    admin_msg = (
        f"[Aadhaar Lookup]\nUser: {user.full_name} (@{user.username})\nUser ID: {user.id}\n"
        f"Aadhaar: {aadhaar}\nURL: {url}\n\nAPI response (JSON):\n{json.dumps(data, indent=2, ensure_ascii=False)[:4000]}"
    )
    try:
        await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=admin_msg)
    except Exception:
        logger.exception("Failed to send admin message")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error(msg="Exception while handling an update:", exc_info=context.error)


def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    # Handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))
    app.add_error_handler(error_handler)

    print("Bot running (polling). Press Ctrl+C to stop.")
    app.run_polling()


if __name__ == "__main__":
    main()