"""Full PixelLab (.plp) parser (schema-resilient), Auto-Detector, Lossless Re-packer, and PNG Renderer."""

import io
import json
import os
import re
import zipfile

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

from fonts import fetch_font_bytes, get_font_by_id

TEXT_KEYS = {
    "text", "txt", "mtext", "textstring", "text_content",
    "content", "string", "str", "label", "value", "t",
}
FONT_KEYS = ("font", "fontPath", "fontName", "typeface", "customFont", "f")
X_KEYS = ("x", "posX", "tx", "left", "translateX", "px")
Y_KEYS = ("y", "posY", "ty", "top", "translateY", "py")
SIZE_KEYS = ("size", "textSize", "fontSize", "s")
COLOR_KEYS = ("color", "textColor", "fillColor", "c")

SKIP_ENUM_VALUES = {
    "true", "false", "null", "none", "normal", "bold", "italic", "bold_italic",
    "left", "right", "center", "top", "bottom", "solid", "linear", "radial",
    "default", "sans-serif", "serif", "monospace", "auto", "fill", "stroke",
    "text", "image", "sticker", "shape", "arrow", "draw", "bezier", "preset",
}


def detect_image_mime(data: bytes, entry_name: str = "") -> tuple[str, str] | None:
    if len(data) >= 12:
        if data[:4] == b"\x89PNG":
            return ("png", "image/png")
        if data[:3] == b"\xff\xd8\xff":
            return ("jpg", "image/jpeg")
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ("webp", "image/webp")
    m = re.search(r"\.(png|jpe?g|webp)$", entry_name, re.I)
    if m:
        ext = "jpg" if m.group(1).lower() == "jpeg" else m.group(1).lower()
        return (ext, "image/jpeg" if ext == "jpg" else f"image/{ext}")
    return None


def _read_num(obj: dict, keys: tuple[str, ...]) -> float | None:
    if not isinstance(obj, dict):
        return None
    for k in keys:
        v = obj.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    pos = obj.get("position")
    if isinstance(pos, dict):
        for k in keys:
            v = pos.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return float(v)
    return None


def _find_font_field(obj: dict) -> tuple[str | None, str | None]:
    if not isinstance(obj, dict):
        return (None, None)
    for k in FONT_KEYS:
        if isinstance(obj.get(k), str):
            return (k, obj[k])
    return (None, None)


def _android_int_to_rgba(val) -> tuple[int, int, int, int]:
    if isinstance(val, str):
        s = val.strip().lstrip("#")
        if len(s) == 6:
            try:
                return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
            except ValueError:
                pass
        if len(s) == 8:
            try:
                return (int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16), int(s[0:2], 16))
            except ValueError:
                pass
    if isinstance(val, int) and not isinstance(val, bool):
        u = val & 0xFFFFFFFF
        a = (u >> 24) & 0xFF
        r = (u >> 16) & 0xFF
        g = (u >> 8) & 0xFF
        b = u & 0xFF
        return (r, g, b, a if a > 0 else 255)
    return (20, 20, 20, 255)


def _is_human_readable_text(val: str) -> bool:
    s = val.strip()
    if not s or len(s) > 300:
        return False
    low = s.lower()
    if low in SKIP_ENUM_VALUES:
        return False
    # Skip file paths, asset filenames, URLs
    if re.search(r"\.(png|jpe?g|webp|ttf|otf|plp|json|xml|svg|gif)$", low):
        return False
    if low.startswith(("http://", "https://", "/", "storage/", "emulated/", "fonts/", "images/", "data:")):
        return False
    # Skip hex colors or pure hex/UUID hashes
    if re.fullmatch(r"#?[0-9a-f]{6,8}", low):
        return False
    if re.fullmatch(r"[0-9a-f\-]{16,}", low):
        return False
    # Skip pure numbers (unless formatted like a date 10/01/2005)
    if re.fullmatch(r"[\d\.\-\+,]+", s) and not re.search(r"\d{1,2}[\/\-.]\d{1,2}[\/\-.]\d{2,4}", s):
        return False
    # Skip single snake_case or ALL_CAPS technical tokens (e.g. ALIGN_CENTER, text_layer)
    if " " not in s and re.fullmatch(r"[A-Z0-9_]{3,}", s):
        return False
    if " " not in s and "_" in s and re.fullmatch(r"[a-z0-9_]+", s):
        return False
    # Accept if it contains Arabic/Bengali/Devanagari/non-ASCII letters, date, or Latin words
    if re.search(r"[\u0600-\u06FF\u0980-\u09FF\u0900-\u097F]", s):
        return True
    if re.search(r"\d{1,2}[\/\-.]\d{1,2}[\/\-.]\d{2,4}", s):
        return True
    if re.search(r"[A-Za-z]{2,}", s):
        return True
    return False


def _extract_text_layers(root) -> list[dict]:
    tier1_layers = []
    tier2_layers = []

    def make_entry(layers_list, path, parent_obj, parent_path, txt):
        font_key, font_val = _find_font_field(parent_obj)
        color_raw = None
        if isinstance(parent_obj, dict):
            for ck in COLOR_KEYS:
                if ck in parent_obj:
                    color_raw = parent_obj[ck]
                    break
        layers_list.append({
            "id": len(layers_list),
            "path": list(path),
            "parent_path": list(parent_path),
            "text": txt,
            "x": _read_num(parent_obj, X_KEYS),
            "y": _read_num(parent_obj, Y_KEYS),
            "size": _read_num(parent_obj, SIZE_KEYS),
            "color": color_raw,
            "font_key": font_key,
            "font_val": font_val,
        })

    def walk(node, path, parent_obj=None, parent_path=None):
        if isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, path + [idx], node, path)
            return

        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, str):
                    if k.lower() in TEXT_KEYS and _is_human_readable_text(v):
                        make_entry(tier1_layers, path + [k], node, path, v)
                    elif _is_human_readable_text(v):
                        # Skip keys that clearly hold font/image/file names
                        if not re.search(r"(font|path|file|img|image|src|uri|url|id|uuid|type|mode|align|style|name_id)", k, re.I):
                            make_entry(tier2_layers, path + [k], node, path, v)
                elif isinstance(v, (dict, list)):
                    walk(v, path + [k], node, path)
            return

        if isinstance(node, str) and parent_path is not None and _is_human_readable_text(node):
            make_entry(tier2_layers, path, parent_obj, parent_path, node)

    walk(root, [])

    # Prefer Tier 1 (explicit text keys) if found; otherwise fall back to Tier 2 (universal text finder)
    chosen = tier1_layers if tier1_layers else tier2_layers
    for i, item in enumerate(chosen):
        item["id"] = i
    return chosen


def _try_parse_json(data: bytes):
    if not data or data[0] in (0x89, 0xFF, 0x00):
        return None
    try:
        text = data.decode("utf-8").strip()
        if not (text.startswith("{") or text.startswith("[")):
            return None
        return json.loads(text)
    except Exception:
        return None


def _find_preset_entry(files: dict[str, bytes]) -> tuple[str, object] | None:
    names = [n for n in files.keys() if not n.endswith("/")]

    # Score all valid JSON entries and pick the one with the most extracted text layers
    best = None
    best_score = -1

    for n in names:
        if re.search(r"\.(png|jpe?g|webp|ttf|otf|woff2?)$", n, re.I):
            continue
        if detect_image_mime(files[n], n):
            continue
        parsed = _try_parse_json(files[n])
        if parsed is None:
            continue
        layers = _extract_text_layers(parsed)
        score = len(layers) * 10 + (5 if re.search(r"(preset|project|data|text)", n, re.I) else 0)
        if score > best_score:
            best_score = score
            best = (n, parsed)

    return best


def _find_adjacent_layer(label: dict, layers: list[dict], direction: str, filter_fn=None):
    if label["x"] is None or label["y"] is None:
        return None
    row_tol = 60.0
    cands = []
    for other in layers:
        if other["id"] == label["id"]:
            continue
        if other["x"] is None or other["y"] is None:
            continue
        if abs(other["y"] - label["y"]) > row_tol:
            continue
        if filter_fn and not filter_fn(other["text"]):
            continue
        if direction == "right" and other["x"] <= label["x"]:
            continue
        if direction == "left" and other["x"] >= label["x"]:
            continue
        cands.append(other)

    if not cands:
        return None
    cands.sort(key=lambda o: abs(o["x"] - label["x"]) + abs(o["y"] - label["y"]) * 2)
    return cands[0]


def detect_core_fields(layers: list[dict]) -> dict:
    result = {"name_en": None, "dob": None, "name_ar": None}

    # 1. English Name
    for layer in layers:
        t = layer["text"]
        m = re.match(r"^(\s*(?:full\s*)?name\s*[:\-]\s*)(.+)$", t, re.I)
        if m:
            result["name_en"] = {"layer_id": layer["id"], "prefix": m.group(1), "current": m.group(2).strip()}
            break
        if re.match(r"^\s*(?:full\s*)?name\s*[:\-]?\s*$", t, re.I):
            adj = _find_adjacent_layer(layer, layers, "right", lambda s: bool(re.search(r"[A-Za-z]", s)))
            if adj:
                result["name_en"] = {"layer_id": adj["id"], "prefix": "", "current": adj["text"].strip()}
                break

    # 2. Date of Birth
    dob_inline = re.compile(r"^(\s*(?:date\s*(?:of|f)?\s*birth|d\.?\s*o\.?\s*b\.?|birth\s*date)\s*[:\-]\s*)(.+)$", re.I)
    dob_label = re.compile(r"^\s*(?:date\s*(?:of|f)?\s*birth|d\.?\s*o\.?\s*b\.?|birth\s*date)\s*[:\-]?\s*$", re.I)
    date_re = re.compile(r"\b(?:\d{1,2}[\/\-.]\d{1,2}[\/\-.]\d{2,4}|\d{4}[\/\-.]\d{1,2}[\/\-.]\d{1,2})\b")

    for layer in layers:
        t = layer["text"]
        m = dob_inline.match(t)
        if m:
            result["dob"] = {"layer_id": layer["id"], "prefix": m.group(1), "current": m.group(2).strip()}
            break
        if dob_label.match(t):
            adj = _find_adjacent_layer(layer, layers, "right", lambda s: bool(re.search(r"\d", s)))
            if adj:
                result["dob"] = {"layer_id": adj["id"], "prefix": "", "current": adj["text"].strip()}
                break

    if not result["dob"]:
        for layer in layers:
            if date_re.search(layer["text"]):
                result["dob"] = {"layer_id": layer["id"], "prefix": "", "current": layer["text"].strip()}
                break

    # 3. Arabic Name
    ar_inline = re.compile(r"^(\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]\s*)(.+)$")
    ar_label = re.compile(r"^\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]?\s*$")
    has_ar = lambda s: bool(re.search(r"[\u0600-\u06FF]", s))

    for layer in layers:
        t = layer["text"]
        m = ar_inline.match(t)
        if m:
            result["name_ar"] = {"layer_id": layer["id"], "prefix": m.group(1), "current": m.group(2).strip()}
            break
        if ar_label.match(t):
            adj = (
                _find_adjacent_layer(layer, layers, "left", has_ar)
                or _find_adjacent_layer(layer, layers, "any", has_ar)
            )
            if adj:
                result["name_ar"] = {"layer_id": adj["id"], "prefix": "", "current": adj["text"].strip()}
                break

    if not result["name_ar"]:
        for layer in layers:
            if has_ar(layer["text"]) and not ar_label.match(layer["text"]):
                result["name_ar"] = {"layer_id": layer["id"], "prefix": "", "current": layer["text"].strip()}
                break

    return result


def parse_plp_bytes(plp_bytes: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(plp_bytes), "r") as zf:
        files = {name: zf.read(name) for name in zf.namelist() if not name.endswith("/")}

    found = _find_preset_entry(files)
    if not found:
        entries = ", ".join(list(files.keys())[:10])
        raise ValueError(f"No JSON preset found inside .plp archive. Entries: {entries}")

    preset_name, preset_json = found
    layers = _extract_text_layers(preset_json)

    photos = []
    for entry_name, data in files.items():
        if entry_name == preset_name:
            continue
        if re.search(r"\.(ttf|otf|plp|json|txt)$", entry_name, re.I):
            continue
        info = detect_image_mime(data, entry_name)
        if info:
            ext, mime = info
            photos.append({
                "index": len(photos) + 1,
                "entry_name": entry_name,
                "ext": ext,
                "mime": mime,
                "size": len(data),
            })

    return {
        "preset_name": preset_name,
        "layers": layers,
        "photos": photos,
        "auto_detected": detect_core_fields(layers),
        "files": files,
    }


def _set_by_path(root, path: list, value):
    curr = root
    for key in path[:-1]:
        curr = curr[key]
    curr[path[-1]] = value


def _get_by_path(root, path: list):
    curr = root
    for key in path:
        curr = curr[key]
    return curr


def repack_plp(
    original_plp_bytes: bytes,
    session: dict,
    photo_replacements: dict[str, bytes],
    font_replacements: dict[int, tuple[str, bytes]],
) -> bytes:
    with zipfile.ZipFile(io.BytesIO(original_plp_bytes), "r") as zf:
        files = {name: zf.read(name) for name in zf.namelist() if not name.endswith("/")}

    preset_name = session["preset_name"]
    preset_json = json.loads(files[preset_name].decode("utf-8"))

    for layer_id_str, new_text in session.get("pending_text", {}).items():
        layer = session["layers"][int(layer_id_str)]
        _set_by_path(preset_json, layer["path"], new_text)

    has_fonts_dir = any(k.startswith("fonts/") for k in files.keys())
    for layer_id, (file_name, font_bytes) in font_replacements.items():
        layer = session["layers"][int(layer_id)]
        arc_path = f"fonts/{file_name}" if has_fonts_dir else file_name
        files[arc_path] = font_bytes
        parent = _get_by_path(preset_json, layer["parent_path"])
        if isinstance(parent, dict):
            parent[layer["font_key"] or "font"] = arc_path

    for entry_name, img_bytes in photo_replacements.items():
        if entry_name in files:
            files[entry_name] = img_bytes

    files[preset_name] = json.dumps(preset_json, ensure_ascii=False).encode("utf-8")

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return out.getvalue()


def _load_pil_font(is_arabic: bool, size: int, custom_bytes: bytes | None = None):
    size = max(12, int(size or 36))
    if custom_bytes:
        try:
            return ImageFont.truetype(io.BytesIO(custom_bytes), size=size)
        except Exception:
            pass

    font_id = "cairo_bold" if is_arabic else "roboto_bold"
    fmeta = get_font_by_id(font_id)
    if fmeta:
        try:
            return ImageFont.truetype(io.BytesIO(fetch_font_bytes(fmeta)), size=size)
        except Exception:
            pass

    for fallback in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if os.path.exists(fallback):
            return ImageFont.truetype(fallback, size=size)
    return ImageFont.load_default()


def render_plp_to_png(
    edited_plp_bytes: bytes,
    session: dict,
    font_replacements: dict[int, tuple[str, bytes]],
) -> bytes:
    parsed = parse_plp_bytes(edited_plp_bytes)
    files = parsed["files"]
    photos = parsed["photos"]

    canvas = None
    best_area = 0
    for p in photos:
        try:
            im = Image.open(io.BytesIO(files[p["entry_name"]])).convert("RGBA")
            area = im.width * im.height
            if area > best_area:
                best_area = area
                canvas = im
        except Exception:
            continue

    if canvas is None:
        canvas = Image.new("RGBA", (1280, 720), (255, 255, 255, 255))

    draw = ImageDraw.Draw(canvas)

    for layer in parsed["layers"]:
        txt = layer["text"]
        if not txt.strip():
            continue

        is_ar = bool(re.search(r"[\u0600-\u06FF]", txt))
        render_txt = get_display(arabic_reshaper.reshape(txt)) if is_ar else txt

        custom_font_bytes = None
        if layer["id"] in font_replacements:
            custom_font_bytes = font_replacements[layer["id"]][1]
        elif layer["font_val"] and layer["font_val"] in files:
            custom_font_bytes = files[layer["font_val"]]

        font = _load_pil_font(is_ar, int(layer["size"] or 36), custom_font_bytes)
        color = _android_int_to_rgba(layer["color"])

        x = layer["x"] if layer["x"] is not None else 40
        y = layer["y"] if layer["y"] is not None else 40 + layer["id"] * 50

        if 0 <= x <= 1.0 and 0 <= y <= 1.0:
            x = x * canvas.width
            y = y * canvas.height

        draw.text((x, y), render_txt, font=font, fill=color)

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()
