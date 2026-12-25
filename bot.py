"""Direct PNG Template Telegram Bot with ON/OFF & 10-minute Auto-Sleep (Zero-AI)."""

import asyncio
import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from renderer import render_calibration_grid, render_card_png
from translate import english_name_to_arabic

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

CONFIG_PATH = os.environ.get("CONFIG_PATH", "config.json")
IDLE_TIMEOUT_SECONDS = 600  # 10 minutes auto-sleep

# Per-chat active state: { chat_id: { "active": bool, "last_active": float } }
CHAT_STATES: dict[int, dict] = {}


def load_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def wake_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Wake Up / ON", callback_data="power:on")]
    ])


def touch_activity(chat_id: int) -> None:
    state = CHAT_STATES.setdefault(chat_id, {"active": True, "last_active": time.time()})
    state["last_active"] = time.time()


def is_awake(chat_id: int) -> bool:
    state = CHAT_STATES.get(chat_id)
    if not state:
        return False
    if state["active"] and (time.time() - state["last_active"]) >= IDLE_TIMEOUT_SECONDS:
        state["active"] = False
    return state["active"]


def parse_kv_text(text: str) -> dict:
    result = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = k.strip().upper().replace(" ", "_")
        val = v.strip()
        if not val:
            continue
        if key in ("NAME", "NAME_EN", "ENGLISH_NAME"):
            result["name_en"] = val
        elif key in ("DOB", "DATE", "DATE_OF_BIRTH", "BIRTH"):
            result["dob"] = val
        elif key in ("ARABIC", "NAME_AR", "AR"):
            result["name_ar"] = val
    return result


def start_health_server():
    """Lightweight HTTP server so Render/Koyeb free web service stays healthy."""
    port = int(os.environ.get("PORT", "10000"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"PNG Template Telegram Bot is running.")

        def log_message(self, format, *args):
            return

    server = HTTPServer(("0.0.0.0", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logger.info("Health server listening on port %s", port)


async def idle_watcher(app: Application):
    """Background task that auto-sleeps any chat after 10 minutes of inactivity."""
    while True:
        await asyncio.sleep(30)
        now = time.time()
        for chat_id, state in list(CHAT_STATES.items()):
            if state["active"] and (now - state["last_active"]) >= IDLE_TIMEOUT_SECONDS:
                state["active"] = False
                try:
                    await app.bot.send_message(
                        chat_id=chat_id,
                        text="10 minutes inactive. Bot is now OFF (Sleep Mode).",
                        reply_markup=wake_keyboard(),
                    )
                except Exception:
                    pass


async def post_init(app: Application):
    asyncio.create_task(idle_watcher(app))


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    CHAT_STATES[chat_id] = {"active": True, "last_active": time.time()}

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("Turn OFF (Sleep)", callback_data="power:off")]
    ])
    await update.message.reply_html(
        "<b>Direct PNG Card Generator Bot (ON)</b>\n\n"
        "Send a <b>Photo</b> with this 2-line caption:\n"
        "<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>\n"
        "Arabic name is auto-generated from English Name, with a preview before PNG export.\n\n"
        "Optional 3rd line to set Arabic manually:\n"
        "<pre>Arabic: رحيم أحمد</pre>\n\n"
        "Commands: /on, /off, /grid, /reset\n"
        "Auto-sleep: turns OFF after 10 minutes of inactivity.",
        reply_markup=keyboard,
    )


async def cmd_on(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    CHAT_STATES[chat_id] = {"active": True, "last_active": time.time()}
    await update.message.reply_html(
        "Bot is now <b>ON</b>. Send a photo and Name/DOB to generate your PNG.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("Turn OFF (Sleep)", callback_data="power:off")]
        ]),
    )


async def cmd_off(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    CHAT_STATES[chat_id] = {"active": False, "last_active": time.time()}
    context.user_data.clear()
    await update.message.reply_text(
        "Bot is now OFF (Sleep Mode). Tap below or send /on when you need it.",
        reply_markup=wake_keyboard(),
    )


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_awake(chat_id):
        await update.message.reply_text("Bot is currently OFF.", reply_markup=wake_keyboard())
        return
    touch_activity(chat_id)
    context.user_data.clear()
    await update.message.reply_text("Cleared current draft. Send a photo and Name/DOB anytime.")


async def cmd_grid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_awake(chat_id):
        await update.message.reply_text("Bot is currently OFF.", reply_markup=wake_keyboard())
        return
    touch_activity(chat_id)
    try:
        cfg = load_config()
        grid_png = render_calibration_grid(cfg, step=100)
        await update.message.reply_document(
            document=grid_png,
            filename="template_grid.png",
            caption=(
                "Red lines = X coordinate, Blue lines = Y coordinate, Green box = photo_box.\n"
                "Update these numbers in config.json."
            ),
        )
    except Exception as exc:
        await update.message.reply_text(f"Grid error: {exc}")


async def send_preview(update: Update, context: ContextTypes.DEFAULT_TYPE):
    draft = context.user_data.get("draft", {})
    lines = ["<b>Preview Before Generating PNG:</b>"]
    lines.append(f"- English Name: <code>{draft.get('name_en') or '(not set)'}</code>")
    lines.append(f"- Date of Birth: <code>{draft.get('dob') or '(not set)'}</code>")
    lines.append(f"- Arabic Name: <code>{draft.get('name_ar') or '(not set)'}</code>")
    lines.append(f"- Photo: <b>{'Attached' if draft.get('photo_file_id') else 'Not attached'}</b>")

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("Generate PNG Now", callback_data="gen:png")],
        [
            InlineKeyboardButton("Fix Arabic Name", callback_data="fix:ar"),
            InlineKeyboardButton("Turn OFF", callback_data="power:off"),
        ],
    ])
    await update.effective_message.reply_html("\n".join(lines), reply_markup=keyboard)


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_awake(chat_id):
        await update.message.reply_text("Bot is currently OFF.", reply_markup=wake_keyboard())
        return
    touch_activity(chat_id)

    draft = context.user_data.setdefault("draft", {})
    draft["photo_file_id"] = update.message.photo[-1].file_id

    caption = (update.message.caption or "").strip()
    if caption:
        parsed = parse_kv_text(caption)
        draft.update(parsed)
        if parsed.get("name_en") and not parsed.get("name_ar"):
            draft["name_ar"] = english_name_to_arabic(parsed["name_en"])
        await send_preview(update, context)
    else:
        await update.message.reply_html(
            "Photo saved! Now send:\n<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>"
        )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_awake(chat_id):
        await update.message.reply_text("Bot is currently OFF.", reply_markup=wake_keyboard())
        return
    touch_activity(chat_id)

    text = (update.message.text or "").strip()
    draft = context.user_data.setdefault("draft", {})

    if context.user_data.get("awaiting_ar"):
        draft["name_ar"] = text
        context.user_data["awaiting_ar"] = False
        await send_preview(update, context)
        return

    parsed = parse_kv_text(text)
    if not parsed:
        await update.message.reply_html(
            "Send details in this format:\n<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>"
        )
        return

    draft.update(parsed)
    if parsed.get("name_en") and not parsed.get("name_ar"):
        draft["name_ar"] = english_name_to_arabic(parsed["name_en"])

    await send_preview(update, context)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = update.effective_chat.id
    data = query.data or ""

    if data == "power:on":
        CHAT_STATES[chat_id] = {"active": True, "last_active": time.time()}
        await query.edit_message_text(
            "Bot is now ON! Send a photo with Name and DOB.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Turn OFF (Sleep)", callback_data="power:off")]
            ]),
        )
        return

    if data == "power:off":
        CHAT_STATES[chat_id] = {"active": False, "last_active": time.time()}
        context.user_data.clear()
        await query.edit_message_text(
            "Bot is now OFF (Sleep Mode).",
            reply_markup=wake_keyboard(),
        )
        return

    if not is_awake(chat_id):
        await query.edit_message_text("Bot is currently OFF.", reply_markup=wake_keyboard())
        return
    touch_activity(chat_id)

    if data == "fix:ar":
        context.user_data["awaiting_ar"] = True
        await query.message.reply_text("Send the exact Arabic name you want to use:")
        return

    if data == "gen:png":
        draft = context.user_data.get("draft", {})
        await query.edit_message_text("Generating your PNG image...")
        try:
            cfg = load_config()
            photo_bytes = None
            if draft.get("photo_file_id"):
                tg_file = await context.bot.get_file(draft["photo_file_id"])
                photo_bytes = bytes(await tg_file.download_as_bytearray())

            png_bytes = render_card_png(
                cfg,
                name_en=draft.get("name_en", ""),
                dob=draft.get("dob", ""),
                name_ar=draft.get("name_ar", ""),
                user_photo_bytes=photo_bytes,
            )

            safe_name = (draft.get("name_en") or "card").replace(" ", "_")
            await query.message.reply_photo(
                photo=png_bytes,
                caption="Preview (compressed by Telegram)",
            )
            await query.message.reply_document(
                document=png_bytes,
                filename=f"{safe_name}.png",
                caption="Full-quality PNG file.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Turn OFF (Sleep)", callback_data="power:off")]
                ]),
            )
        except Exception as exc:
            await query.message.reply_text(f"PNG generation failed: {exc}")


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN environment variable.")

    if os.environ.get("PORT"):
        start_health_server()

    app = Application.builder().token(token).post_init(post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("on", cmd_on))
    app.add_handler(CommandHandler("off", cmd_off))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("grid", cmd_grid))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_callback))

    logger.info("Bot started (polling mode with 10-min auto-sleep).")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()