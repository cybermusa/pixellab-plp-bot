"""Professional PixelLab (.plp) Editor Telegram Bot for Render.com (Zero-AI, 100% Free).

Features:
- Persistent Bottom Menu + Inline Interactive Dashboard
- Edit ALL text layers, replace ALL embedded photos, embed custom .ttf/.otf fonts
- Smart Auto-Detection for English Name, Date of Birth, and Arabic Name
- Automatic free English-to-Arabic transliteration with preview confirmation
- Dual Export: Lossless .plp AND Direct PNG render
- Manual ON/OFF controls + 10-minute automatic Sleep Mode
"""

import asyncio
import html
import logging
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from bijoy import unicode_to_bijoy
from fonts import FONT_CATALOG, fetch_font_bytes, get_font_by_id
from plp_engine import parse_plp_bytes, render_plp_to_png, repack_plp
from translate import english_name_to_arabic, translate_text

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

IDLE_TIMEOUT_SECONDS = 600  # 10 minutes auto-sleep

# Per-chat session store in memory (lightweight, stores Telegram file_ids + edit queues)
SESSIONS: dict[int, dict] = {}


def new_session() -> dict:
    return {
        "active": True,
        "last_active": time.time(),
        "plp_file_id": None,
        "plp_file_name": "project.plp",
        "preset_name": None,
        "layers": [],
        "photos": [],
        "auto_detected": {},
        "pending_text": {},   # { layer_id_str: new_text }
        "pending_photo": {},  # { entry_name: telegram_file_id }
        "pending_font": {},   # { layer_id_str: font_id }
        "bijoy_mode": False,
        "awaiting": None,     # { type, target }
        "draft_bulk": None,
    }


def get_session(chat_id: int) -> dict:
    if chat_id not in SESSIONS:
        SESSIONS[chat_id] = new_session()
    return SESSIONS[chat_id]


def touch(session: dict) -> None:
    session["last_active"] = time.time()


def is_awake(session: dict) -> bool:
    if session["active"] and (time.time() - session["last_active"]) >= IDLE_TIMEOUT_SECONDS:
        session["active"] = False
    return session["active"]


def esc(val) -> str:
    return html.escape(str(val or ""))


def short_label(text: str, limit: int = 34) -> str:
    one = " ".join(str(text or "").split())
    return one if len(one) <= limit else one[: limit - 1] + "..."


def bottom_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("Open Menu"), KeyboardButton("Quick Edit Guide")],
            [KeyboardButton("Bot ON"), KeyboardButton("Bot OFF (Sleep)")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def wake_inline_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Power ON (Wake Up Bot)", callback_data="power:on")]
    ])


def main_dashboard_keyboard(session: dict) -> InlineKeyboardMarkup:
    edits = (
        len(session["pending_text"])
        + len(session["pending_photo"])
        + len(session["pending_font"])
    )
    ad = session.get("auto_detected") or {}
    has_auto = bool(ad.get("name_en") or ad.get("dob") or ad.get("name_ar"))

    rows = []
    if has_auto:
        rows.append([
            InlineKeyboardButton("Quick Edit (Name + DOB + Auto Arabic)", callback_data="menu:quick")
        ])
    rows.append([
        InlineKeyboardButton(f"Edit All Texts ({len(session['layers'])})", callback_data="menu:text:0"),
        InlineKeyboardButton(f"Replace Photos ({len(session['photos'])})", callback_data="menu:photo"),
    ])
    rows.append([
        InlineKeyboardButton("Change Font", callback_data="menu:font:0"),
        InlineKeyboardButton("Bulk / Placeholder", callback_data="menu:bulk"),
    ])
    rows.append([
        InlineKeyboardButton(f"Export PLP ({edits})", callback_data="export:plp"),
        InlineKeyboardButton(f"Export PNG ({edits})", callback_data="export:png"),
    ])
    rows.append([
        InlineKeyboardButton(f"Bijoy Mode: {'ON' if session['bijoy_mode'] else 'OFF'}", callback_data="toggle:bijoy"),
        InlineKeyboardButton("Turn OFF (Sleep)", callback_data="power:off"),
    ])
    return InlineKeyboardMarkup(rows)


def current_layer_text(session: dict, layer_id: int) -> str:
    return session["pending_text"].get(str(layer_id), session["layers"][layer_id]["text"])


def dashboard_summary_html(session: dict) -> str:
    pending_t = len(session["pending_text"])
    pending_p = len(session["pending_photo"])
    pending_f = len(session["pending_font"])

    lines = [
        "<b>PixelLab Studio Control Panel</b>",
        f"Project File: <code>{esc(session['plp_file_name'])}</code>",
        f"Layers Detected: <b>{len(session['layers'])}</b> Text | <b>{len(session['photos'])}</b> Image",
        f"Queued Changes: <b>{pending_t}</b> Text | <b>{pending_p}</b> Photo | <b>{pending_f}</b> Font",
    ]

    ad = session.get("auto_detected") or {}
    if ad.get("name_en") or ad.get("dob") or ad.get("name_ar"):
        lines.append("")
        lines.append("<b>Auto-Detected Key Fields:</b>")
        if ad.get("name_en"):
            lid = ad["name_en"]["layer_id"]
            lines.append(f"- English Name: <code>{esc(current_layer_text(session, lid))}</code>")
        if ad.get("dob"):
            lid = ad["dob"]["layer_id"]
            lines.append(f"- Date of Birth: <code>{esc(current_layer_text(session, lid))}</code>")
        if ad.get("name_ar"):
            lid = ad["name_ar"]["layer_id"]
            lines.append(f"- Arabic Name: <code>{esc(current_layer_text(session, lid))}</code>")

    lines.append("")
    lines.append("Select an action from the menu below:")
    return "\n".join(lines)


def start_health_server():
    port = int(os.environ.get("PORT", "10000"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"PixelLab PLP Studio Bot is running.")

        def log_message(self, format, *args):
            return

    server = HTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    logger.info("Health server active on port %s", port)


async def idle_watcher(app: Application):
    while True:
        await asyncio.sleep(30)
        now = time.time()
        for chat_id, session in list(SESSIONS.items()):
            if session["active"] and (now - session["last_active"]) >= IDLE_TIMEOUT_SECONDS:
                session["active"] = False
                session["awaiting"] = None
                try:
                    await app.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "<b>Auto-Sleep Activated</b>\n"
                            "No activity detected for 10 minutes. The bot is now OFF to keep your workspace clean.\n\n"
                            "Tap below or press <b>Bot ON</b> anytime to resume."
                        ),
                        parse_mode="HTML",
                        reply_markup=wake_inline_keyboard(),
                    )
                except Exception:
                    pass


async def post_init(app: Application):
    await app.bot.set_my_commands([
        BotCommand("start", "Start bot and view instructions"),
        BotCommand("menu", "Open project control panel"),
        BotCommand("on", "Wake up / turn ON the bot"),
        BotCommand("off", "Sleep / turn OFF the bot"),
        BotCommand("reset", "Clear current project session"),
    ])
    asyncio.create_task(idle_watcher(app))


async def send_welcome(update: Update):
    text = (
        "<b>PixelLab (.plp) Professional Editor Bot</b>\n"
        "Status: <b>ONLINE</b> (Auto-Sleep: 10 min)\n\n"
        "<b>How to Use:</b>\n"
        "1. Upload any <code>.plp</code> project file directly to this chat.\n"
        "2. Use the Control Panel buttons to edit <b>any text layer</b>, replace <b>any image</b>, or change <b>fonts</b>.\n"
        "3. Export your finished work as a lossless <b>.plp</b> file or a direct <b>.png</b> image.\n\n"
        "<b>Quick Edit Format (Auto Arabic Included):</b>\n"
        "<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>\n"
        "Optional 3rd line to set Arabic manually:\n"
        "<pre>Arabic: رحيم أحمد</pre>\n\n"
        "Use the menu buttons below anytime to navigate."
    )
    await update.effective_message.reply_html(text, reply_markup=bottom_menu_keyboard())


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_chat.id)
    session["active"] = True
    touch(session)
    await send_welcome(update)


async def cmd_on(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_chat.id)
    session["active"] = True
    touch(session)
    if session["plp_file_id"]:
        await update.effective_message.reply_html(
            "<b>Bot Status: ONLINE</b>\nYour previous project is still loaded.\n\n"
            + dashboard_summary_html(session),
            reply_markup=main_dashboard_keyboard(session),
        )
    else:
        await update.effective_message.reply_html(
            "<b>Bot Status: ONLINE</b>\nUpload any <code>.plp</code> file to open the Control Panel.",
            reply_markup=bottom_menu_keyboard(),
        )


async def cmd_off(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_chat.id)
    session["active"] = False
    session["awaiting"] = None
    await update.effective_message.reply_html(
        "<b>Bot Status: OFF (Sleep Mode)</b>\n"
        "All incoming messages are paused until you turn the bot back ON.",
        reply_markup=wake_inline_keyboard(),
    )


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_chat.id)
    if not is_awake(session):
        await update.effective_message.reply_html(
            "<b>Bot is Currently OFF</b>\nTap below to wake up the bot.",
            reply_markup=wake_inline_keyboard(),
        )
        return
    touch(session)
    if not session["plp_file_id"]:
        await update.effective_message.reply_html(
            "<b>No Active Project</b>\nPlease upload a <code>.plp</code> file first to open the Control Panel.",
            reply_markup=bottom_menu_keyboard(),
        )
        return
    await update.effective_message.reply_html(
        dashboard_summary_html(session),
        reply_markup=main_dashboard_keyboard(session),
    )


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    SESSIONS[chat_id] = new_session()
    await update.effective_message.reply_html(
        "<b>Session Reset Complete</b>\nUpload a new <code>.plp</code> file whenever you are ready.",
        reply_markup=bottom_menu_keyboard(),
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    session = get_session(chat_id)

    if not is_awake(session):
        await update.message.reply_html(
            "<b>Bot is Currently OFF</b>\nTap below or press <b>Bot ON</b> before uploading files.",
            reply_markup=wake_inline_keyboard(),
        )
        return
    touch(session)

    doc = update.message.document
    fname = doc.file_name or ""

    # If user is replacing a photo by sending an image as a Document
    if session["awaiting"] and session["awaiting"]["type"] == "photo":
        target = session["awaiting"]["target"]
        session["pending_photo"][target] = doc.file_id
        session["awaiting"] = None
        await update.message.reply_html(
            f"<b>Photo Queued Successfully</b>\nTarget asset: <code>{esc(target)}</code>\n\n"
            + dashboard_summary_html(session),
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    if not fname.lower().endswith(".plp"):
        await update.message.reply_html(
            "<b>Unsupported File Format</b>\nPlease upload a valid PixelLab <code>.plp</code> file."
        )
        return

    status_msg = await update.message.reply_html("<b>Analyzing Project...</b>\nReading layers and embedded assets.")
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        plp_bytes = bytes(await tg_file.download_as_bytearray())
        parsed = parse_plp_bytes(plp_bytes)

        fresh = new_session()
        fresh["plp_file_id"] = doc.file_id
        fresh["plp_file_name"] = fname
        fresh["preset_name"] = parsed["preset_name"]
        fresh["layers"] = parsed["layers"]
        fresh["photos"] = parsed["photos"]
        fresh["auto_detected"] = parsed["auto_detected"]
        SESSIONS[chat_id] = fresh

        await status_msg.edit_text(
            dashboard_summary_html(fresh),
            parse_mode="HTML",
            reply_markup=main_dashboard_keyboard(fresh),
        )
    except Exception as exc:
        await status_msg.edit_text(
            f"<b>Could Not Read Project</b>\nDetails: <code>{esc(exc)}</code>",
            parse_mode="HTML",
        )


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    session = get_session(chat_id)
    if not is_awake(session):
        await update.message.reply_html("<b>Bot is Currently OFF</b>", reply_markup=wake_inline_keyboard())
        return
    touch(session)

    if session["awaiting"] and session["awaiting"]["type"] == "photo":
        target = session["awaiting"]["target"]
        session["pending_photo"][target] = update.message.photo[-1].file_id
        session["awaiting"] = None
        await update.message.reply_html(
            f"<b>Photo Queued Successfully</b>\nTarget asset: <code>{esc(target)}</code>\n\n"
            + dashboard_summary_html(session),
            reply_markup=main_dashboard_keyboard(session),
        )
    else:
        await update.message.reply_html(
            "<b>No Photo Slot Selected</b>\nOpen <b>Replace Photos</b> from the Control Panel first, then send your replacement image.",
            reply_markup=main_dashboard_keyboard(session) if session["plp_file_id"] else bottom_menu_keyboard(),
        )


def _looks_like_kv(text: str) -> bool:
    return bool(re.search(r"^(name|dob|date|birth|arabic|ar|title|l\d+)\s*:", text, re.I | re.M))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    session = get_session(chat_id)
    text = (update.message.text or "").strip()

    # Handle persistent bottom keyboard buttons
    if text == "Bot ON":
        await cmd_on(update, context)
        return
    if text == "Bot OFF (Sleep)":
        await cmd_off(update, context)
        return
    if text == "Open Menu":
        await cmd_menu(update, context)
        return
    if text == "Quick Edit Guide":
        await send_welcome(update)
        return

    if not is_awake(session):
        await update.message.reply_html(
            "<b>Bot is Currently OFF</b>\nTap below or press <b>Bot ON</b> to activate.",
            reply_markup=wake_inline_keyboard(),
        )
        return
    touch(session)

    if not session["plp_file_id"]:
        await update.message.reply_html(
            "<b>No Active Project</b>\nUpload a <code>.plp</code> file first to start editing.",
            reply_markup=bottom_menu_keyboard(),
        )
        return

    awaiting = session.get("awaiting")
    if awaiting and awaiting["type"] == "text":
        lid = awaiting["target"]
        final_val = unicode_to_bijoy(text) if session["bijoy_mode"] else text
        session["pending_text"][str(lid)] = final_val
        session["awaiting"] = None
        await update.message.reply_html(
            f"<b>Layer #{lid + 1} Updated</b>\nNew value: <code>{esc(final_val)}</code>\n\n"
            + dashboard_summary_html(session),
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    if awaiting and awaiting["type"] == "arabic_override" and session.get("draft_bulk"):
        session["draft_bulk"]["name_ar"] = text
        session["awaiting"] = None
        await send_bulk_preview(update, session)
        return

    if (awaiting and awaiting["type"] in ("quick", "bulk")) or _looks_like_kv(text):
        await process_kv_input(update, session, text)
        return

    await update.message.reply_html(
        "<b>Choose an Option</b>\nUse the Control Panel buttons below, or send <code>Name: ...</code> and <code>DOB: ...</code> lines.",
        reply_markup=main_dashboard_keyboard(session),
    )


async def process_kv_input(update: Update, session: dict, text: str):
    kv = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = k.strip().upper().replace(" ", "_")
        val = v.strip()
        if key and val:
            kv[key] = val

    draft = {
        "name_en": kv.get("NAME") or kv.get("NAME_EN") or kv.get("ENGLISH_NAME"),
        "dob": kv.get("DOB") or kv.get("DATE") or kv.get("DATE_OF_BIRTH") or kv.get("BIRTH"),
        "name_ar": kv.get("ARABIC") or kv.get("NAME_AR") or kv.get("AR"),
        "extra": {},
    }

    ad = session.get("auto_detected") or {}
    if draft["name_en"] and not draft["name_ar"] and (ad.get("name_ar") or _has_placeholder(session, "NAME_AR")):
        draft["name_ar"] = english_name_to_arabic(draft["name_en"])

    for key, val in kv.items():
        m = re.match(r"^L(\d+)$", key)
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(session["layers"]):
                draft["extra"][str(idx)] = unicode_to_bijoy(val) if session["bijoy_mode"] else val
            continue

        token = "{" + key + "}"
        for layer in session["layers"]:
            if token in layer["text"]:
                base = draft["extra"].get(str(layer["id"]), current_layer_text(session, layer["id"]))
                rep = unicode_to_bijoy(val) if session["bijoy_mode"] else val
                draft["extra"][str(layer["id"])] = base.replace(token, rep)

        if key.endswith("_EN"):
            base_key = key[:-3]
            for suffix, lang_code in (("_AR", "ar"), ("_BN", "bn"), ("_HI", "hi")):
                paired = base_key + suffix
                if paired not in kv and _has_placeholder(session, paired):
                    translated = translate_text(val, "en", lang_code)
                    if lang_code == "bn" and session["bijoy_mode"]:
                        translated = unicode_to_bijoy(translated)
                    ptoken = "{" + paired + "}"
                    for layer in session["layers"]:
                        if ptoken in layer["text"]:
                            draft["extra"][str(layer["id"])] = layer["text"].replace(ptoken, translated)

    session["draft_bulk"] = draft
    session["awaiting"] = None
    await send_bulk_preview(update, session)


def _has_placeholder(session: dict, key_upper: str) -> bool:
    token = "{" + key_upper + "}"
    return any(token in l["text"] for l in session["layers"])


async def send_bulk_preview(update: Update, session: dict):
    d = session.get("draft_bulk") or {}
    lines = ["<b>Review Changes Before Applying</b>"]
    if d.get("name_en"):
        lines.append(f"- English Name: <code>{esc(d['name_en'])}</code>")
    if d.get("dob"):
        lines.append(f"- Date of Birth: <code>{esc(d['dob'])}</code>")
    if d.get("name_ar"):
        lines.append(f"- Arabic Name (Auto): <code>{esc(d['name_ar'])}</code>")
    if d.get("extra"):
        lines.append(f"- Matched Custom Layers: <b>{len(d['extra'])}</b>")

    if len(lines) == 1:
        await update.effective_message.reply_html(
            "<b>No Matching Fields Found</b>\nSend details in this format:\n<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>"
        )
        return

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Apply & Export PLP", callback_data="bulk:export_plp"),
            InlineKeyboardButton("Apply & Export PNG", callback_data="bulk:export_png"),
        ],
        [
            InlineKeyboardButton("Apply (Continue Editing)", callback_data="bulk:apply"),
            InlineKeyboardButton("Fix Arabic Name", callback_data="bulk:edit_ar"),
        ],
        [InlineKeyboardButton("Cancel", callback_data="menu:main")],
    ])
    await update.effective_message.reply_html("\n".join(lines), reply_markup=kb)


def _commit_bulk_draft(session: dict):
    d = session.get("draft_bulk")
    if not d:
        return
    ad = session.get("auto_detected") or {}
    if d.get("name_en") and ad.get("name_en"):
        info = ad["name_en"]
        session["pending_text"][str(info["layer_id"])] = f"{info['prefix']}{d['name_en']}"
    if d.get("dob") and ad.get("dob"):
        info = ad["dob"]
        session["pending_text"][str(info["layer_id"])] = f"{info['prefix']}{d['dob']}"
    if d.get("name_ar") and ad.get("name_ar"):
        info = ad["name_ar"]
        session["pending_text"][str(info["layer_id"])] = f"{info['prefix']}{d['name_ar']}"
    for lid, val in d.get("extra", {}).items():
        session["pending_text"][str(lid)] = val
    session["draft_bulk"] = None


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = update.effective_chat.id
    session = get_session(chat_id)
    data = query.data or ""

    if data == "power:on":
        session["active"] = True
        touch(session)
        if session["plp_file_id"]:
            await query.edit_message_text(
                dashboard_summary_html(session),
                parse_mode="HTML",
                reply_markup=main_dashboard_keyboard(session),
            )
        else:
            await query.edit_message_text(
                "<b>Bot Status: ONLINE</b>\nUpload any <code>.plp</code> file to open the Control Panel.",
                parse_mode="HTML",
            )
        return

    if data == "power:off":
        session["active"] = False
        session["awaiting"] = None
        await query.edit_message_text(
            "<b>Bot Status: OFF (Sleep Mode)</b>\nTap below whenever you want to wake up the bot.",
            parse_mode="HTML",
            reply_markup=wake_inline_keyboard(),
        )
        return

    if not is_awake(session):
        await query.edit_message_text(
            "<b>Bot is Currently OFF</b>\nTap below to wake up the bot.",
            parse_mode="HTML",
            reply_markup=wake_inline_keyboard(),
        )
        return
    touch(session)

    if not session["plp_file_id"]:
        await query.edit_message_text(
            "<b>Session Expired</b>\nPlease upload your <code>.plp</code> file again.",
            parse_mode="HTML",
        )
        return

    if data == "menu:main":
        session["awaiting"] = None
        await query.edit_message_text(
            dashboard_summary_html(session),
            parse_mode="HTML",
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    if data == "toggle:bijoy":
        session["bijoy_mode"] = not session["bijoy_mode"]
        await query.edit_message_text(
            dashboard_summary_html(session),
            parse_mode="HTML",
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    if data == "menu:quick":
        session["awaiting"] = {"type": "quick", "target": None}
        await query.edit_message_text(
            "<b>Quick Edit Mode (Auto Arabic)</b>\n\n"
            "Send your new details in a single message:\n"
            "<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>\n"
            "Arabic name will be generated automatically with a confirmation preview.\n"
            "To specify Arabic manually, add a 3rd line: <code>Arabic: ...</code>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")]]),
        )
        return

    if data == "menu:bulk":
        session["awaiting"] = {"type": "bulk", "target": None}
        await query.edit_message_text(
            "<b>Bulk & Placeholder Edit Mode</b>\n\n"
            "Send multiple <code>Key: Value</code> lines in one message:\n"
            "- Auto Fields: <code>Name:</code>, <code>DOB:</code>, <code>Arabic:</code>\n"
            "- Template Tags: <code>TITLE:</code>, <code>DATE:</code> (replaces <code>{TITLE}</code>, <code>{DATE}</code>)\n"
            "- Direct Layer Index: <code>L1: New Text</code>, <code>L2: New Text</code>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")]]),
        )
        return

    if data.startswith("menu:text:"):
        page = int(data.split(":")[2])
        per_page = 8
        total = len(session["layers"])
        start = page * per_page
        chunk = session["layers"][start : start + per_page]

        rows = [
            [InlineKeyboardButton(
                f"{l['id'] + 1}. {short_label(current_layer_text(session, l['id']))}",
                callback_data=f"edit_text:{l['id']}",
            )]
            for l in chunk
        ]
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("Previous", callback_data=f"menu:text:{page - 1}"))
        if start + per_page < total:
            nav.append(InlineKeyboardButton("Next", callback_data=f"menu:text:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")])

        await query.edit_message_text(
            f"<b>Select a Text Layer to Edit</b> (Page {page + 1} | Bijoy: <b>{'ON' if session['bijoy_mode'] else 'OFF'}</b>):",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("edit_text:"):
        lid = int(data.split(":")[1])
        session["awaiting"] = {"type": "text", "target": lid}
        await query.edit_message_text(
            f"<b>Editing Text Layer #{lid + 1}</b>\n\n"
            f"Current Text:\n<code>{esc(current_layer_text(session, lid))}</code>\n\n"
            "Send the replacement text now:",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="menu:text:0")]]),
        )
        return

    if data == "menu:photo":
        if not session["photos"]:
            await query.edit_message_text(
                "<b>No Embedded Images Found</b>\nThis project does not contain replaceable images.",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")]]),
            )
            return

        await query.message.reply_html(f"<b>Loading {len(session['photos'])} Embedded Image(s)...</b>")
        tg_file = await context.bot.get_file(session["plp_file_id"])
        plp_bytes = bytes(await tg_file.download_as_bytearray())
        parsed = parse_plp_bytes(plp_bytes)

        for idx, p in enumerate(session["photos"][:10]):
            img_bytes = parsed["files"].get(p["entry_name"])
            if not img_bytes:
                continue
            await query.message.reply_photo(
                photo=img_bytes,
                caption=f"<b>Photo {p['index']}</b>\nAsset: <code>{esc(p['entry_name'])}</code>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton(f"Replace Photo {p['index']}", callback_data=f"pick_photo:{idx}")
                ]]),
            )
        await query.message.reply_html(
            "Tap a <b>Replace Photo</b> button under any preview above.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")]]),
        )
        return

    if data.startswith("pick_photo:"):
        idx = int(data.split(":")[1])
        photo = session["photos"][idx]
        session["awaiting"] = {"type": "photo", "target": photo["entry_name"]}
        await query.message.reply_html(
            f"<b>Replacing Photo {photo['index']}</b>\n"
            f"Target asset: <code>{esc(photo['entry_name'])}</code>\n\n"
            "Send your new image now (as Photo or File):",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="menu:main")]]),
        )
        return

    if data.startswith("menu:font:"):
        page = int(data.split(":")[2])
        per_page = 8
        total = len(session["layers"])
        start = page * per_page
        chunk = session["layers"][start : start + per_page]

        rows = [
            [InlineKeyboardButton(
                f"{l['id'] + 1}. {short_label(current_layer_text(session, l['id']))}",
                callback_data=f"font_layer:{l['id']}",
            )]
            for l in chunk
        ]
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("Previous", callback_data=f"menu:font:{page - 1}"))
        if start + per_page < total:
            nav.append(InlineKeyboardButton("Next", callback_data=f"menu:font:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")])

        await query.edit_message_text(
            "<b>Select a Text Layer to Change Font:</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("font_layer:"):
        lid = int(data.split(":")[1])
        rows = [
            [InlineKeyboardButton(f["label"], callback_data=f"set_font:{lid}:{f['id']}")]
            for f in FONT_CATALOG
        ]
        rows.append([InlineKeyboardButton("Back", callback_data="menu:font:0")])
        await query.edit_message_text(
            f"<b>Choose a Font for Layer #{lid + 1}:</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("set_font:"):
        _, lid_str, font_id = data.split(":")
        font = get_font_by_id(font_id)
        if font:
            session["pending_font"][lid_str] = font_id
            await query.edit_message_text(
                f"<b>Font Queued:</b> {esc(font['label'])} for Layer #{int(lid_str) + 1}\n\n"
                + dashboard_summary_html(session),
                parse_mode="HTML",
                reply_markup=main_dashboard_keyboard(session),
            )
        return

    if data == "bulk:apply":
        _commit_bulk_draft(session)
        await query.edit_message_text(
            "<b>Edits Queued Successfully</b>\n\n" + dashboard_summary_html(session),
            parse_mode="HTML",
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    if data == "bulk:edit_ar":
        session["awaiting"] = {"type": "arabic_override", "target": None}
        await query.message.reply_html("<b>Custom Arabic Name</b>\nSend the exact Arabic text you want to use:")
        return

    if data == "bulk:export_plp":
        _commit_bulk_draft(session)
        await run_export(query, context, session, mode="plp")
        return

    if data == "bulk:export_png":
        _commit_bulk_draft(session)
        await run_export(query, context, session, mode="png")
        return

    if data == "export:plp":
        await run_export(query, context, session, mode="plp")
        return

    if data == "export:png":
        await run_export(query, context, session, mode="png")


async def run_export(query, context: ContextTypes.DEFAULT_TYPE, session: dict, mode: str):
    label = "PNG Image" if mode == "png" else "Edited PLP File"
    status = await query.message.reply_html(f"<b>Exporting {label}...</b>\nApplying all queued changes.")
    try:
        orig_file = await context.bot.get_file(session["plp_file_id"])
        orig_bytes = bytes(await orig_file.download_as_bytearray())

        photo_map = {}
        for entry_name, fid in session.get("pending_photo", {}).items():
            pf = await context.bot.get_file(fid)
            photo_map[entry_name] = bytes(await pf.download_as_bytearray())

        font_map = {}
        for lid_str, font_id in session.get("pending_font", {}).items():
            fmeta = get_font_by_id(font_id)
            if fmeta:
                font_map[int(lid_str)] = (fmeta["file_name"], fetch_font_bytes(fmeta))

        edited_plp = repack_plp(orig_bytes, session, photo_map, font_map)
        base_name = re.sub(r"\.plp$", "", session["plp_file_name"], flags=re.I)

        if mode == "plp":
            await query.message.reply_document(
                document=edited_plp,
                filename=f"{base_name}_edited.plp",
                caption="<b>Export Complete</b>\nYour lossless edited PixelLab (.plp) file is ready.",
                parse_mode="HTML",
                reply_markup=main_dashboard_keyboard(session),
            )
        else:
            png_bytes = render_plp_to_png(edited_plp, session, font_map)
            await query.message.reply_photo(
                photo=png_bytes,
                caption="<b>PNG Preview</b> (Telegram compressed)",
                parse_mode="HTML",
            )
            await query.message.reply_document(
                document=png_bytes,
                filename=f"{base_name}_edited.png",
                caption="<b>Export Complete</b>\nFull-resolution PNG image generated from your edited .plp project.",
                parse_mode="HTML",
                reply_markup=main_dashboard_keyboard(session),
            )

        await status.delete()
    except Exception as exc:
        await status.edit_text(
            f"<b>Export Failed</b>\nDetails: <code>{esc(exc)}</code>",
            parse_mode="HTML",
        )


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN environment variable.")

    if os.environ.get("PORT"):
        start_health_server()

    app = Application.builder().token(token).post_init(post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_menu))
    app.add_handler(CommandHandler("on", cmd_on))
    app.add_handler(CommandHandler("off", cmd_off))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_callback))

    logger.info("PixelLab PLP Studio Bot started.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
