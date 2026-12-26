"""Professional PixelLab (.plp) Editor Telegram Bot for Render.com (Zero-AI, 100% Free).

Upgraded:
- Smart multi-direction auto-detection for English Name, Date of Birth (all formats), and Arabic Name
- Manual layer mapping (Set Name / DOB / Arabic layers) so wrong layers are never overwritten
- Exact Before -> After preview before applying changes
- High-Resolution PNG renderer (HD 2400px+ / Ultra HD 3600px+ / Original) with 300 DPI lossless export
- Lossless .plp repacker preserving ZIP structure, embedded fonts, and full-res replaced photos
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
    ReplyKeyboardRemove,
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
from plp_engine import parse_plp_bytes, render_plp_to_png_info, repack_plp
from translate import english_name_to_arabic, translate_text

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

IDLE_TIMEOUT_SECONDS = 600  # 10 minutes auto-sleep
CACHE_DIR = "/tmp/plp_cache"
SESSIONS: dict[int, dict] = {}

RES_ORDER = ("hd", "uhd", "original")
RES_LABELS = {
    "hd": "HD (2400px+)",
    "uhd": "Ultra HD (3600px+)",
    "original": "Original",
}

FIELD_TITLES = {
    "name_en": "English Name",
    "dob": "Date of Birth",
    "name_ar": "Arabic Name",
}


def new_session() -> dict:
    return {
        "active": True,
        "last_active": time.time(),
        "plp_file_id": None,
        "plp_file_name": "project.plp",
        "plp_cache_path": None,
        "preset_name": None,
        "layers": [],
        "photos": [],
        "auto_detected": {},
        "pending_text": {},
        "pending_photo": {},
        "pending_font": {},
        "bijoy_mode": False,
        "resolution_mode": "hd",
        "awaiting": None,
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
    has_auto = bool(ad.get("name_en") or ad.get("dob") or ad.get("name_ar") or ad.get("main_photo"))
    res_mode = session.get("resolution_mode", "hd")

    rows = []
    if has_auto:
        rows.append([
            InlineKeyboardButton("Quick Edit (Name + DOB + Photo)", callback_data="menu:quick")
        ])
    rows.append([
        InlineKeyboardButton(f"Edit All Texts ({len(session['layers'])})", callback_data="menu:text:0"),
        InlineKeyboardButton(f"Replace Photos ({len(session['photos'])})", callback_data="menu:photo"),
    ])
    rows.append([
        InlineKeyboardButton("Map Name/DOB Layers", callback_data="menu:map"),
        InlineKeyboardButton("Change Font", callback_data="menu:font:0"),
    ])
    rows.append([
        InlineKeyboardButton("Bulk / Placeholder", callback_data="menu:bulk"),
        InlineKeyboardButton(f"Quality: {RES_LABELS.get(res_mode, 'HD')}", callback_data="toggle:res"),
    ])
    rows.append([
        InlineKeyboardButton(f"Export PLP ({edits})", callback_data="export:plp"),
        InlineKeyboardButton(f"Export HD PNG ({edits})", callback_data="export:png"),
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
    res_label = RES_LABELS.get(session.get("resolution_mode", "hd"), "HD (2400px+)")

    lines = [
        "<b>PixelLab Studio Control Panel</b>",
        f"Project File: <code>{esc(session['plp_file_name'])}</code>",
        f"Layers: <b>{len(session['layers'])}</b> Text | <b>{len(session['photos'])}</b> Image",
        f"Queued Changes: <b>{pending_t}</b> Text | <b>{pending_p}</b> Photo | <b>{pending_f}</b> Font",
        f"PNG Output Quality: <b>{esc(res_label)}</b> (300 DPI Lossless)",
    ]

    ad = session.get("auto_detected") or {}
    lines.append("")
    lines.append("<b>Mapped Key Fields:</b>")
    for fk in ("name_en", "dob", "name_ar"):
        info = ad.get(fk)
        title = FIELD_TITLES[fk]
        if info and 0 <= info["layer_id"] < len(session["layers"]):
            lid = info["layer_id"]
            lines.append(f"- {title} (Layer #{lid + 1}): <code>{esc(current_layer_text(session, lid))}</code>")
        else:
            lines.append(f"- {title}: <i>Not mapped (tap Map Name/DOB Layers)</i>")
    mp = ad.get("main_photo")
    if mp:
        status_p = " (New photo queued)" if mp["entry_name"] in session.get("pending_photo", {}) else ""
        lines.append(f"- Main Photo: <code>Photo #{mp['index']}</code>{status_p}")

    lines.append("")
    lines.append("Select an action below:")
    return "\n".join(lines)


async def load_plp_bytes(context: ContextTypes.DEFAULT_TYPE, session: dict) -> bytes:
    cache_path = session.get("plp_cache_path")
    if cache_path and os.path.exists(cache_path):
        with open(cache_path, "rb") as f:
            return f.read()
    tg_file = await context.bot.get_file(session["plp_file_id"])
    data = bytes(await tg_file.download_as_bytearray())
    if cache_path:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache_path, "wb") as f:
            f.write(data)
    return data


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
                            "No activity for 10 minutes. The bot is now OFF.\n\n"
                            "Tap below or use <b>/on</b> from the Menu icon anytime to resume."
                        ),
                        parse_mode="HTML",
                        reply_markup=wake_inline_keyboard(),
                    )
                except Exception:
                    pass


async def post_init(app: Application):
    await app.bot.set_my_commands([
        BotCommand("menu", "Open project control panel"),
        BotCommand("start", "Start bot and view instructions"),
        BotCommand("on", "Turn ON / wake up the bot"),
        BotCommand("off", "Turn OFF / sleep the bot"),
        BotCommand("reset", "Clear current project session"),
    ])
    asyncio.create_task(idle_watcher(app))


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_chat.id)
    session["active"] = True
    touch(session)

    await update.effective_message.reply_html(
        "<b>PixelLab (.plp) Professional Editor Bot</b>\n"
        "Status: <b>ONLINE</b> (Auto-Sleep: 10 min)\n\n"
        "<b>How to Use:</b>\n"
        "1. Upload any <code>.plp</code> project file directly to this chat.\n"
        "2. Verify the auto-detected Name & DOB layers (or adjust via <b>Map Name/DOB Layers</b>).\n"
        "3. Edit texts, replace photos (send as File for full HD), or change fonts.\n"
        "4. Export as lossless <b>.plp</b> or full-resolution <b>HD/Ultra-HD .png</b> (300 DPI).\n\n"
        "<b>Quick Edit Format:</b>\n"
        "<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>\n"
        "Optional 3rd line for custom Arabic:\n"
        "<pre>Arabic: رحيم أحمد</pre>\n\n"
        "Tap the blue <b>Menu</b> icon (bottom-left) anytime for /menu, /on, /off, or /reset.",
        reply_markup=ReplyKeyboardRemove(),
    )


async def cmd_on(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_chat.id)
    session["active"] = True
    touch(session)
    if session["plp_file_id"]:
        await update.effective_message.reply_html(
            "<b>Bot Status: ONLINE</b>\n\n" + dashboard_summary_html(session),
            reply_markup=main_dashboard_keyboard(session),
        )
    else:
        await update.effective_message.reply_html(
            "<b>Bot Status: ONLINE</b>\nUpload any <code>.plp</code> file to open the Control Panel.",
            reply_markup=ReplyKeyboardRemove(),
        )


async def cmd_off(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_chat.id)
    session["active"] = False
    session["awaiting"] = None
    await update.effective_message.reply_html(
        "<b>Bot Status: OFF (Sleep Mode)</b>\n"
        "Incoming messages are paused until you turn the bot back ON.",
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
            reply_markup=ReplyKeyboardRemove(),
        )
        return
    await update.effective_message.reply_html(
        dashboard_summary_html(session),
        reply_markup=main_dashboard_keyboard(session),
    )


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    old = SESSIONS.get(chat_id)
    if old and old.get("plp_cache_path") and os.path.exists(old["plp_cache_path"]):
        try:
            os.remove(old["plp_cache_path"])
        except OSError:
            pass
    SESSIONS[chat_id] = new_session()
    await update.effective_message.reply_html(
        "<b>Session Reset Complete</b>\nUpload a new <code>.plp</code> file whenever you are ready.",
        reply_markup=ReplyKeyboardRemove(),
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    session = get_session(chat_id)

    if not is_awake(session):
        await update.message.reply_html(
            "<b>Bot is Currently OFF</b>\nTap below to wake up the bot before uploading files.",
            reply_markup=wake_inline_keyboard(),
        )
        return
    touch(session)

    doc = update.message.document
    fname = doc.file_name or ""

    if _is_image_doc(doc) and session["plp_file_id"]:
        awaiting = session.get("awaiting")
        caption = (update.message.caption or "").strip()
        if awaiting and awaiting["type"] == "photo":
            target = awaiting["target"]
            session["pending_photo"][target] = doc.file_id
            session["awaiting"] = None
            if session.get("draft_bulk"):
                await send_bulk_preview(update, session)
            else:
                await update.message.reply_html(
                    f"<b>Full-Resolution Photo Queued (Auto-Fit 4-Corner)</b>\nTarget asset: <code>{esc(target)}</code>\n\n"
                    + dashboard_summary_html(session),
                    reply_markup=main_dashboard_keyboard(session),
                )
            return
        if (awaiting and awaiting["type"] in ("quick", "bulk")) or _looks_like_kv(caption):
            target = _get_main_photo_entry(session)
            if target:
                session["pending_photo"][target] = doc.file_id
            if caption and _looks_like_kv(caption):
                await process_kv_input(update, session, caption)
                return
            if session.get("draft_bulk"):
                session["awaiting"] = None
                await send_bulk_preview(update, session)
                return
            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("Export HD PNG Now", callback_data="export:png"),
                    InlineKeyboardButton("Export PLP Now", callback_data="export:plp"),
                ],
                [InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")],
            ])
            await update.message.reply_html(
                "<b>Photo Queued (Auto-Fit 4-Corner Box)</b>\n"
                "Now send <code>Name: ...</code> and <code>DOB: ...</code> to edit text too, or tap Export below:",
                reply_markup=kb,
            )
            return

    if not fname.lower().endswith(".plp"):
        await update.message.reply_html(
            "<b>Unsupported File Format</b>\nPlease upload a valid PixelLab <code>.plp</code> file."
        )
        return

    status_msg = await update.message.reply_html("<b>Analyzing Project...</b>\nReading layers, coordinates, and embedded assets.")
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        plp_bytes = bytes(await tg_file.download_as_bytearray())

        # Remove previous cached .plp file so old project bytes can never bleed into a new upload
        old_sess = SESSIONS.get(chat_id)
        if old_sess and old_sess.get("plp_cache_path") and os.path.exists(old_sess["plp_cache_path"]):
            try:
                os.remove(old_sess["plp_cache_path"])
            except OSError:
                pass

        os.makedirs(CACHE_DIR, exist_ok=True)
        project_id = f"{int(time.time() * 1000)}"
        cache_path = os.path.join(CACHE_DIR, f"{chat_id}_{project_id}.plp")
        with open(cache_path, "wb") as f:
            f.write(plp_bytes)

        parsed = parse_plp_bytes(plp_bytes)

        fresh = new_session()
        fresh["project_id"] = project_id
        fresh["plp_file_id"] = doc.file_id
        fresh["plp_file_name"] = fname
        fresh["plp_cache_path"] = cache_path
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

    if not session["plp_file_id"]:
        await update.message.reply_html(
            "<b>No Active Project</b>\nUpload a <code>.plp</code> file first to open the Control Panel."
        )
        return

    caption = (update.message.caption or "").strip()
    awaiting = session.get("awaiting")
    file_id = update.message.photo[-1].file_id

    if awaiting and awaiting["type"] == "photo":
        target = awaiting["target"]
        session["pending_photo"][target] = file_id
        session["awaiting"] = None
        if session.get("draft_bulk"):
            await send_bulk_preview(update, session)
            return
        await update.message.reply_html(
            f"<b>Photo Queued (Auto-Fit 4-Corner)</b>\nTarget asset: <code>{esc(target)}</code>\n"
            "<i>Tip: Send as File (Document) for maximum sharpness.</i>\n\n"
            + dashboard_summary_html(session),
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    target = _get_main_photo_entry(session)
    if target:
        session["pending_photo"][target] = file_id
        if caption and _looks_like_kv(caption):
            await process_kv_input(update, session, caption)
            return
        if session.get("draft_bulk"):
            session["awaiting"] = None
            await send_bulk_preview(update, session)
            return
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Export HD PNG Now", callback_data="export:png"),
                InlineKeyboardButton("Export PLP Now", callback_data="export:plp"),
            ],
            [InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")],
        ])
        await update.message.reply_html(
            "<b>Main Photo Queued (Auto-Fit 4-Corner Box)</b>\n"
            "Your photo will automatically fill the exact 4-corner photo frame cleanly.\n\n"
            "Send <code>Name: ...</code> and <code>DOB: ...</code> now to edit text too, or tap Export below:",
            reply_markup=kb,
        )
    else:
        await update.message.reply_html(
            "<b>No Embedded Photo Slot Found</b>\nThis .plp project does not contain a replaceable photo slot.",
            reply_markup=main_dashboard_keyboard(session),
        )



def _get_main_photo_entry(session: dict) -> str | None:
    mp = (session.get("auto_detected") or {}).get("main_photo")
    if mp and mp.get("entry_name"):
        return mp["entry_name"]
    if session.get("photos"):
        return session["photos"][0]["entry_name"]
    return None


def _is_image_doc(doc) -> bool:
    mime = (doc.mime_type or "").lower()
    fname = (doc.file_name or "").lower()
    return mime.startswith("image/") or fname.endswith((".png", ".jpg", ".jpeg", ".webp"))


def _looks_like_kv(text: str) -> bool:
    return bool(re.search(r"^(name|full\s*name|english\s*name|dob|date|date\s*of\s*birth|birth|arabic|ar|title|l\d+)\s*:", text, re.I | re.M))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    session = get_session(chat_id)
    text = (update.message.text or "").strip()

    if not is_awake(session):
        await update.message.reply_html(
            "<b>Bot is Currently OFF</b>\nTap below to wake up the bot.",
            reply_markup=wake_inline_keyboard(),
        )
        return
    touch(session)

    if not session["plp_file_id"]:
        await update.message.reply_html(
            "<b>No Active Project</b>\nUpload a <code>.plp</code> file first to open the Control Panel."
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
        key = re.sub(r"\s+", "_", k.strip().upper())
        val = v.strip()
        if key and val:
            kv[key] = val

    draft = {
        "name_en": kv.get("NAME") or kv.get("FULL_NAME") or kv.get("NAME_EN") or kv.get("ENGLISH_NAME"),
        "dob": kv.get("DOB") or kv.get("DATE") or kv.get("DATE_OF_BIRTH") or kv.get("BIRTH") or kv.get("BIRTH_DATE"),
        "name_ar": kv.get("ARABIC") or kv.get("NAME_AR") or kv.get("AR") or kv.get("ARABIC_NAME"),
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
    ad = session.get("auto_detected") or {}
    lines = ["<b>Review Changes Before Applying</b>"]
    matched_count = 0
    unmapped_warnings = []

    for fk in ("name_en", "dob", "name_ar"):
        val = d.get(fk)
        if not val:
            continue
        title = FIELD_TITLES[fk]
        info = ad.get(fk)
        if info and 0 <= info["layer_id"] < len(session["layers"]):
            lid = info["layer_id"]
            old_txt = current_layer_text(session, lid)
            new_txt = f"{info.get('prefix', '')}{val}"
            lines.append(
                f"- <b>{title}</b> (Layer #{lid + 1}):\n"
                f"  <code>{esc(old_txt)}</code> -> <code>{esc(new_txt)}</code>"
            )
            matched_count += 1
        else:
            unmapped_warnings.append(f"- <b>{title}</b> (<code>{esc(val)}</code>) has no mapped layer!")

    for lid_str, new_val in d.get("extra", {}).items():
        lid = int(lid_str)
        old_txt = current_layer_text(session, lid)
        lines.append(
            f"- <b>Layer #{lid + 1}</b>:\n"
            f"  <code>{esc(old_txt)}</code> -> <code>{esc(new_val)}</code>"
        )
        matched_count += 1

    if unmapped_warnings:
        lines.append("")
        lines.append("<b>Warning (Unmapped Fields):</b>")
        lines.extend(unmapped_warnings)
        lines.append("Tap <b>Map Name/DOB Layers</b> to assign them first.")

    if matched_count == 0:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("Map Name/DOB Layers", callback_data="menu:map")],
            [InlineKeyboardButton("Edit All Texts", callback_data="menu:text:0")],
            [InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")],
        ])
        await update.effective_message.reply_html(
            "\n".join(lines) if unmapped_warnings else (
                "<b>No Matching Fields Found</b>\nSend details in this format:\n"
                "<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>"
            ),
            reply_markup=kb,
        )
        return

    mp_entry = _get_main_photo_entry(session)
    if mp_entry and mp_entry in session.get("pending_photo", {}):
        lines.append("- <b>Main Photo</b>: <code>New photo queued (Auto-Fit 4-Corner)</code>")

    kb_rows = [
        [
            InlineKeyboardButton("Apply & Export PLP", callback_data="bulk:export_plp"),
            InlineKeyboardButton("Apply & Export HD PNG", callback_data="bulk:export_png"),
        ],
        [
            InlineKeyboardButton("Add / Change Photo", callback_data="bulk:add_photo"),
            InlineKeyboardButton("Fix Arabic Name", callback_data="bulk:edit_ar"),
        ],
        [
            InlineKeyboardButton("Apply (Continue Editing)", callback_data="bulk:apply"),
            InlineKeyboardButton("Wrong Layer? Remap", callback_data="menu:map"),
        ],
        [InlineKeyboardButton("Cancel", callback_data="menu:main")],
    ]
    await update.effective_message.reply_html("\n".join(lines), reply_markup=InlineKeyboardMarkup(kb_rows))


def _commit_bulk_draft(session: dict):
    d = session.get("draft_bulk")
    if not d:
        return
    ad = session.get("auto_detected") or {}
    for fk in ("name_en", "dob", "name_ar"):
        val = d.get(fk)
        info = ad.get(fk)
        if val and info and 0 <= info["layer_id"] < len(session["layers"]):
            prefix = info.get("prefix", "")
            session["pending_text"][str(info["layer_id"])] = f"{prefix}{val}"
            for ex_id in info.get("extra_layer_ids", []):
                if 0 <= ex_id < len(session["layers"]):
                    session["pending_text"][str(ex_id)] = val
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

    if data == "toggle:res":
        cur = session.get("resolution_mode", "hd")
        idx = RES_ORDER.index(cur) if cur in RES_ORDER else 0
        session["resolution_mode"] = RES_ORDER[(idx + 1) % len(RES_ORDER)]
        await query.edit_message_text(
            dashboard_summary_html(session),
            parse_mode="HTML",
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    if data == "menu:map":
        ad = session.get("auto_detected") or {}
        rows = []
        for fk in ("name_en", "dob", "name_ar"):
            info = ad.get(fk)
            cur_txt = f"Layer #{info['layer_id'] + 1}" if info else "Not Set"
            rows.append([InlineKeyboardButton(
                f"Set {FIELD_TITLES[fk]} ({cur_txt})",
                callback_data=f"map_pick:{fk}:0",
            )])
        mp = ad.get("main_photo")
        mp_lbl = f"Photo #{mp['index']}" if mp else "Not Set"
        if session.get("photos"):
            rows.append([InlineKeyboardButton(f"Set Main Photo Slot ({mp_lbl})", callback_data="map_photo_menu")])
        rows.append([InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")])
        await query.edit_message_text(
            "<b>Map Key Fields to Exact Layers</b>\n"
            "If auto-detect selected the wrong layer for Name, Date of Birth, or Arabic Name, choose the exact layer below:",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("map_pick:"):
        _, fk, page_s = data.split(":")
        page = int(page_s)
        per_page = 8
        total = len(session["layers"])
        start = page * per_page
        chunk = session["layers"][start : start + per_page]

        rows = [
            [InlineKeyboardButton(
                f"{l['id'] + 1}. {short_label(current_layer_text(session, l['id']))}",
                callback_data=f"map_set:{fk}:{l['id']}",
            )]
            for l in chunk
        ]
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("Previous", callback_data=f"map_pick:{fk}:{page - 1}"))
        if start + per_page < total:
            nav.append(InlineKeyboardButton("Next", callback_data=f"map_pick:{fk}:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([InlineKeyboardButton("Back", callback_data="menu:map")])

        await query.edit_message_text(
            f"<b>Select the exact layer for {esc(FIELD_TITLES.get(fk, fk))}:</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("map_set:"):
        _, fk, lid_s = data.split(":")
        lid = int(lid_s)
        layer_txt = current_layer_text(session, lid)
        # Preserve inline label prefix if present (e.g. "Name: " or "DOB: ")
        prefix = ""
        m = re.match(r"^(\s*(?:(?:full\s*)?name|date\s*(?:of|f)?\s*birth|d\.?\s*o\.?\s*b\.?|birth\s*date|الاسم|الإسم)\s*[:\-]\s*)(.+)$", layer_txt, re.I)
        if m:
            prefix = m.group(1)
            cur_val = m.group(2).strip()
        else:
            cur_val = layer_txt.strip()

        session["auto_detected"][fk] = {
            "layer_id": lid,
            "prefix": prefix,
            "current": cur_val,
            "confidence": "manual",
        }
        await query.edit_message_text(
            f"<b>{esc(FIELD_TITLES.get(fk, fk))}</b> mapped to <b>Layer #{lid + 1}</b> (<code>{esc(layer_txt)}</code>).\n\n"
            + dashboard_summary_html(session),
            parse_mode="HTML",
            reply_markup=main_dashboard_keyboard(session),
        )
        return

    if data == "menu:quick":
        session["awaiting"] = {"type": "quick", "target": None}
        await query.edit_message_text(
            "<b>Quick Edit Mode (Name + DOB + Photo)</b>\n\n"
            "<b>Option 1 (All-in-One):</b> Send your new <b>Photo</b> (or Image File) with caption:\n"
            "<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>\n"
            "<b>Option 2 (Step by Step):</b> Send just the <b>Photo</b> or just the <b>Name/DOB text</b> first.\n\n"
            "Your photo will automatically crop & fill the exact 4-corner photo box cleanly.\n"
            "Arabic name is generated automatically (optional 3rd line: <code>Arabic: ...</code>).",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Back to Control Panel", callback_data="menu:main")]]),
        )
        return

    if data == "menu:bulk":
        session["awaiting"] = {"type": "bulk", "target": None}
        await query.edit_message_text(
            "<b>Bulk & Placeholder Edit Mode</b>\n\n"
            "Send multiple <code>Key: Value</code> lines in one message:\n"
            "- Mapped Fields: <code>Name:</code>, <code>DOB:</code>, <code>Arabic:</code>\n"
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
        plp_bytes = await load_plp_bytes(context, session)
        parsed = parse_plp_bytes(plp_bytes)

        for idx, p in enumerate(session["photos"][:10]):
            img_bytes = parsed["files"].get(p["entry_name"])
            if not img_bytes:
                continue
            dims = f"{p['width']}x{p['height']} px" if p.get("width") and p.get("height") else "Unknown"
            await query.message.reply_photo(
                photo=img_bytes,
                caption=f"<b>Photo {p['index']}</b> ({dims})\nAsset: <code>{esc(p['entry_name'])}</code>",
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
            "Send your new image now as a <b>File (Document)</b> for full HD resolution, or as a normal Photo:",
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

    if data == "bulk:add_photo":
        target = _get_main_photo_entry(session)
        if not target:
            await query.message.reply_html("<b>No Photo Slot Found</b> in this .plp project.")
            return
        session["awaiting"] = {"type": "photo", "target": target}
        await query.message.reply_html(
            "<b>Send Your New Photo</b>\n"
            "Send as Photo or Image File (Document). It will automatically fit and fill the exact 4-corner photo frame cleanly.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="menu:main")]]),
        )
        return

    if data == "map_photo_menu":
        rows = [
            [InlineKeyboardButton(
                f"Photo #{p['index']} ({p.get('width', 0)}x{p.get('height', 0)}) - {short_label(p['entry_name'], 20)}",
                callback_data=f"map_photo_set:{idx}",
            )]
            for idx, p in enumerate(session["photos"][:12])
        ]
        rows.append([InlineKeyboardButton("Back", callback_data="menu:map")])
        await query.edit_message_text(
            "<b>Select the Main Photo Slot for Quick Edit:</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("map_photo_set:"):
        idx = int(data.split(":")[1])
        p = session["photos"][idx]
        session["auto_detected"]["main_photo"] = {
            "entry_name": p["entry_name"],
            "obj_key": None,
            "index": p["index"],
            "box_w": float(p.get("width") or 0),
            "box_h": float(p.get("height") or 0),
            "orig_w": p.get("width", 0),
            "orig_h": p.get("height", 0),
        }
        await query.edit_message_text(
            f"<b>Main Photo</b> mapped to <b>Photo #{p['index']}</b> (<code>{esc(p['entry_name'])}</code>).\n\n"
            + dashboard_summary_html(session),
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
    label = "HD PNG Image" if mode == "png" else "Edited PLP File"
    status = await query.message.reply_html(f"<b>Exporting {label}...</b>\nApplying all queued changes.")
    try:
        orig_bytes = await load_plp_bytes(context, session)

        photo_map = {}
        for entry_name, fid in session.get("pending_photo", {}).items():
            pf = await context.bot.get_file(fid)
            photo_map[entry_name] = bytes(await pf.download_as_bytearray())

        font_map = {}
        for lid_str, font_id in session.get("pending_font", {}).items():
            fmeta = get_font_by_id(font_id)
            if fmeta:
                font_map[int(lid_str)] = (fmeta["file_name"], fetch_font_bytes(fmeta))

        edited_plp = await asyncio.to_thread(repack_plp, orig_bytes, session, photo_map, font_map)
        base_name = re.sub(r"\.plp$", "", session["plp_file_name"], flags=re.I)

        if mode == "plp":
            await query.message.reply_document(
                document=edited_plp,
                filename=f"{base_name}_edited.plp",
                caption="<b>Export Complete</b>\nYour lossless edited PixelLab (.plp) file is ready.",
                parse_mode="HTML",
                reply_markup=main_dashboard_keyboard(session),
                write_timeout=180,
                read_timeout=180,
                connect_timeout=60,
            )
        else:
            res_mode = session.get("resolution_mode", "hd")
            png_bytes, out_w, out_h = await asyncio.to_thread(
                render_plp_to_png_info, edited_plp, session, font_map, res_mode
            )
            await query.message.reply_document(
                document=png_bytes,
                filename=f"{base_name}_HD.png",
                caption=(
                    f"<b>Full-Resolution PNG Ready</b>\n"
                    f"Resolution: <b>{out_w} x {out_h} px</b> (300 DPI, Lossless PNG)\n"
                    f"Download this file directly for maximum sharpness."
                ),
                parse_mode="HTML",
                reply_markup=main_dashboard_keyboard(session),
                write_timeout=180,
                read_timeout=180,
                connect_timeout=60,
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

    app = (
        Application.builder()
        .token(token)
        .connect_timeout(60)
        .read_timeout(180)
        .write_timeout(180)
        .media_write_timeout(180)
        .pool_timeout(60)
        .post_init(post_init)
        .build()
    )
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
