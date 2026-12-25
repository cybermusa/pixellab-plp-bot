"""Full PixelLab (.plp) parser (schema-resilient), Smart Auto-Detector, Lossless Re-packer, and High-Resolution PNG Renderer."""

import io
import json
import math
import os
import re
import zipfile

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features as pil_features

from fonts import fetch_font_bytes, get_font_by_id

# Priority-ordered text keys: at most ONE text key is extracted per JSON object
TEXT_KEYS_ORDERED = (
    "text",
    "mtext",
    "textstring",
    "text_content",
    "txt",
    "string",
    "str",
    "content",
    "label",
    "value",
    "t",
)
TEXT_KEYS = set(TEXT_KEYS_ORDERED)

FONT_KEYS = ("font", "fontPath", "fontName", "typeface", "customFont", "mFont", "f")
X_KEYS = ("x", "posX", "tx", "left", "translateX", "translationX", "cx", "centerX", "mX", "offsetX", "px", "xPercent", "relX")
Y_KEYS = ("y", "posY", "ty", "top", "translateY", "translationY", "cy", "centerY", "mY", "offsetY", "py", "yPercent", "relY")
W_KEYS = ("width", "w", "boxWidth", "maxWidth", "mWidth", "textWidth")
H_KEYS = ("height", "h", "boxHeight", "maxHeight", "mHeight", "textHeight")
SIZE_KEYS = ("textSize", "fontSize", "size", "mTextSize", "font_size", "s")
SCALE_KEYS = ("scale", "mScale")
SCALEX_KEYS = ("scaleX", "mScaleX", "sx")
SCALEY_KEYS = ("scaleY", "mScaleY", "sy")
ROT_KEYS = ("rotation", "angle", "rotate", "degree", "mRotation", "rot")
COLOR_KEYS = ("color", "textColor", "fillColor", "mColor", "c")
OPACITY_KEYS = ("opacity", "alpha", "mAlpha")
ALIGN_KEYS = ("align", "alignment", "textAlign", "gravity", "mAlign")
LINE_SPACING_KEYS = ("lineSpacing", "line_spacing", "lineHeight")
LETTER_SPACING_KEYS = ("letterSpacing", "letter_spacing", "spacing")

NON_TEXT_OBJECT_TYPES = {
    "image", "sticker", "shape", "arrow", "draw", "bezier",
    "background", "gradient", "shadow", "stroke", "effect", "filter",
}

SKIP_ENUM_VALUES = {
    "true", "false", "null", "none", "normal", "bold", "italic", "bold_italic",
    "left", "right", "center", "top", "bottom", "solid", "linear", "radial",
    "default", "sans-serif", "serif", "monospace", "auto", "fill", "stroke",
    "text", "image", "sticker", "shape", "arrow", "draw", "bezier", "preset",
    "visible", "hidden", "enabled", "disabled", "start", "end",
}

PREVIEW_IMAGE_RE = re.compile(
    r"(?:^|/)(?:preset|preview|thumb|thumbnail|icon|cover_thumb)\.(?:png|jpe?g|webp)$",
    re.I,
)

# Static boilerplate words that should never be auto-detected as a person's name
STATIC_NAME_BLOCKLIST = {
    "government", "republic", "people", "peoples", "national", "identity",
    "card", "ministry", "department", "authority", "signature", "passport",
    "license", "licence", "driving", "certificate", "blood", "group",
    "nationality", "gender", "sex", "male", "female", "address", "village",
    "district", "division", "post", "office", "code", "issue", "issued",
    "expiry", "expires", "valid", "until", "date", "birth", "dob", "nid",
    "number", "no", "id", "bangladesh", "india", "pakistan", "saudi",
    "arabia", "kingdom", "emirates", "united", "states", "election",
    "commission", "holder", "student", "university", "college", "school",
    "company", "limited", "ltd", "inc", "official", "approved", "verified",
    "father", "mother", "spouse", "husband", "wife",
}

STATIC_ARABIC_BLOCKLIST = (
    "الجمهورية", "بطاقة", "الهوية", "الوطنية", "وزارة", "المملكة",
    "تاريخ", "الميلاد", "الإصدار", "الانتهاء", "الجنسية", "توقيع",
    "صالح", "رقم", "العنوان", "الجنس", "ذكر", "أنثى", "فصيلة",
    "رخصة", "قيادة", "جواز", "سفر", "شهادة", "الأب", "الأم",
)

MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)

DATE_REGEX = re.compile(
    rf"(?:"
    rf"\b\d{{1,2}}[\/\-.]\d{{1,2}}[\/\-.]\d{{2,4}}\b|"
    rf"\b\d{{4}}[\/\-.]\d{{1,2}}[\/\-.]\d{{1,2}}\b|"
    rf"\b\d{{1,2}}[\s\-\/]+{MONTH_PATTERN}[\s,\-\/]+\d{{2,4}}\b|"
    rf"\b{MONTH_PATTERN}[\s\-\/]+\d{{1,2}}(?:st|nd|rd|th)?[\s,\-\/]+\d{{2,4}}\b"
    rf")",
    re.I,
)

ISSUE_EXPIRY_LABEL_RE = re.compile(
    r"\b(?:issue|issued|expiry|expire|expires|expired|valid|until|from|exp|iss)\b|"
    r"(?:الإصدار|الانتهاء|صالح)",
    re.I,
)

RESOLUTION_TARGETS = {
    "original": 0,
    "hd": 2400,
    "uhd": 3600,
}

MAX_RENDER_DIM = 4096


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


def _is_preview_entry(entry_name: str) -> bool:
    return bool(PREVIEW_IMAGE_RE.search(entry_name.replace("\\", "/")))


def _read_num(obj: dict, keys: tuple[str, ...]) -> float | None:
    if not isinstance(obj, dict):
        return None
    for k in keys:
        v = obj.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
        if isinstance(v, str):
            try:
                return float(v.strip())
            except ValueError:
                pass
    for nested_key in ("position", "pos", "transform", "bounds", "rect", "layout", "frame"):
        sub = obj.get(nested_key)
        if isinstance(sub, dict):
            for k in keys:
                v = sub.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return float(v)
    return None


def _read_bool(obj: dict, keys: tuple[str, ...], default: bool | None = None) -> bool | None:
    if not isinstance(obj, dict):
        return default
    for k in keys:
        if k in obj:
            v = obj[k]
            if isinstance(v, bool):
                return v
            if isinstance(v, (int, float)):
                return bool(v)
            if isinstance(v, str):
                low = v.strip().lower()
                if low in ("true", "1", "yes"):
                    return True
                if low in ("false", "0", "no"):
                    return False
    return default


def _read_align(obj: dict) -> str | None:
    if not isinstance(obj, dict):
        return None
    for k in ALIGN_KEYS:
        v = obj.get(k)
        if isinstance(v, str):
            low = v.strip().lower()
            if "center" in low or low == "middle":
                return "center"
            if "right" in low or low == "end":
                return "right"
            if "left" in low or low == "start":
                return "left"
        elif isinstance(v, int) and not isinstance(v, bool):
            # Common Android / PixelLab enum: 0=left, 1=center, 2=right
            if v == 1:
                return "center"
            if v == 2:
                return "right"
            if v == 0:
                return "left"
    return None


def _find_font_field(obj: dict) -> tuple[str | None, str | None]:
    if not isinstance(obj, dict):
        return (None, None)
    for k in FONT_KEYS:
        if isinstance(obj.get(k), str) and obj[k].strip():
            return (k, obj[k].strip())
    return (None, None)


def _android_int_to_rgba(val, default=(20, 20, 20, 255)) -> tuple[int, int, int, int]:
    if isinstance(val, dict):
        r = int(val.get("r", val.get("red", 20)))
        g = int(val.get("g", val.get("green", 20)))
        b = int(val.get("b", val.get("blue", 20)))
        a = val.get("a", val.get("alpha", 255))
        if isinstance(a, float) and 0.0 <= a <= 1.0:
            a = int(round(a * 255))
        return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)), max(0, min(255, int(a))))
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
    return default


def _normalize_opacity(val: float | None) -> float:
    if val is None:
        return 1.0
    if val < 0:
        return 1.0
    if val <= 1.0:
        return float(val)
    if val <= 100.0:
        return float(val) / 100.0
    return min(1.0, float(val) / 255.0)


def _is_human_readable_text(val: str) -> bool:
    s = val.strip()
    if not s or len(s) > 400:
        return False
    low = s.lower()
    if low in SKIP_ENUM_VALUES:
        return False
    # Skip file paths, asset filenames, URLs
    if re.search(r"\.(png|jpe?g|webp|ttf|otf|plp|json|xml|svg|gif|woff2?)$", low):
        return False
    if low.startswith(("http://", "https://", "/", "storage/", "emulated/", "fonts/", "images/", "data:", "content://", "file://")):
        return False
    # Skip hex colors or pure hex/UUID hashes
    if re.fullmatch(r"#?[0-9a-f]{6,8}", low):
        return False
    if re.fullmatch(r"[0-9a-f\-]{16,}", low):
        return False
    # Skip pure numbers unless formatted like a date or multi-digit ID
    if re.fullmatch(r"[\d\.\-\+,]+", s) and not DATE_REGEX.search(s):
        return False
    # Skip single snake_case or ALL_CAPS technical tokens (e.g. ALIGN_CENTER, text_layer)
    if " " not in s and "_" in s and re.fullmatch(r"[A-Za-z0-9_]+", s):
        return False
    # Accept if it contains Arabic/Bengali/Devanagari/non-ASCII letters, date, or Latin words
    if re.search(r"[\u0600-\u06FF\u0980-\u09FF\u0900-\u097F]", s):
        return True
    if DATE_REGEX.search(s):
        return True
    if re.search(r"[A-Za-z]{2,}", s):
        return True
    return False


def _is_non_text_object(node: dict) -> bool:
    t = node.get("type") or node.get("layerType") or node.get("kind")
    if isinstance(t, str) and t.strip().lower() in NON_TEXT_OBJECT_TYPES:
        return True
    return False


def _extract_stroke_shadow(parent_obj: dict) -> dict:
    info = {
        "stroke_enabled": False,
        "stroke_width": 0.0,
        "stroke_color": None,
        "shadow_enabled": False,
        "shadow_radius": 0.0,
        "shadow_dx": 0.0,
        "shadow_dy": 0.0,
        "shadow_color": None,
    }
    if not isinstance(parent_obj, dict):
        return info

    # Stroke
    stroke_obj = parent_obj.get("stroke") if isinstance(parent_obj.get("stroke"), dict) else parent_obj
    sw = _read_num(stroke_obj, ("strokeWidth", "width", "size")) if stroke_obj is not parent_obj else _read_num(parent_obj, ("strokeWidth",))
    sc = stroke_obj.get("strokeColor", stroke_obj.get("color")) if stroke_obj is not parent_obj else parent_obj.get("strokeColor")
    se = _read_bool(parent_obj, ("strokeEnabled", "hasStroke", "isStroke"))
    if se is None and isinstance(parent_obj.get("stroke"), dict):
        se = _read_bool(parent_obj["stroke"], ("enabled", "isEnabled"), default=bool(sw and sw > 0))
    if se or (sw and sw > 0 and sc is not None):
        info["stroke_enabled"] = True
        info["stroke_width"] = float(sw or 2.0)
        info["stroke_color"] = sc

    # Shadow
    shadow_obj = parent_obj.get("shadow") if isinstance(parent_obj.get("shadow"), dict) else parent_obj
    sr = _read_num(shadow_obj, ("shadowRadius", "radius", "blur")) if shadow_obj is not parent_obj else _read_num(parent_obj, ("shadowRadius",))
    sdx = _read_num(shadow_obj, ("shadowDx", "dx", "offsetX")) if shadow_obj is not parent_obj else _read_num(parent_obj, ("shadowDx",))
    sdy = _read_num(shadow_obj, ("shadowDy", "dy", "offsetY")) if shadow_obj is not parent_obj else _read_num(parent_obj, ("shadowDy",))
    shc = shadow_obj.get("shadowColor", shadow_obj.get("color")) if shadow_obj is not parent_obj else parent_obj.get("shadowColor")
    she = _read_bool(parent_obj, ("shadowEnabled", "hasShadow", "isShadow"))
    if she is None and isinstance(parent_obj.get("shadow"), dict):
        she = _read_bool(parent_obj["shadow"], ("enabled", "isEnabled"), default=bool(sr and sr > 0))
    if she or (sr and sr > 0 and shc is not None):
        info["shadow_enabled"] = True
        info["shadow_radius"] = float(sr or 4.0)
        info["shadow_dx"] = float(sdx or 0.0)
        info["shadow_dy"] = float(sdy or 0.0)
        info["shadow_color"] = shc

    return info


def _extract_text_layers(root) -> list[dict]:
    tier1_layers = []
    tier2_layers = []

    def make_entry(layers_list, path, parent_obj, parent_path, txt):
        font_key, font_val = _find_font_field(parent_obj)
        color_raw = None
        bold = False
        italic = False
        all_caps = False
        visible = True
        if isinstance(parent_obj, dict):
            for ck in COLOR_KEYS:
                if ck in parent_obj:
                    color_raw = parent_obj[ck]
                    break
            style_str = str(parent_obj.get("style", "") or "").lower()
            bold = bool(_read_bool(parent_obj, ("bold", "isBold", "mBold"), default=False)) or ("bold" in style_str)
            italic = bool(_read_bool(parent_obj, ("italic", "isItalic", "mItalic"), default=False)) or ("italic" in style_str)
            all_caps = bool(_read_bool(parent_obj, ("allCaps", "uppercase", "isAllCaps"), default=False))
            vis = _read_bool(parent_obj, ("visible", "isVisible", "enabled"), default=True)
            hid = _read_bool(parent_obj, ("hidden", "isHidden"), default=False)
            visible = bool(vis) and not bool(hid)

        scale_base = _read_num(parent_obj, SCALE_KEYS)
        sx = _read_num(parent_obj, SCALEX_KEYS)
        sy = _read_num(parent_obj, SCALEY_KEYS)
        scale_x = sx if sx is not None else (scale_base if scale_base is not None else 1.0)
        scale_y = sy if sy is not None else (scale_base if scale_base is not None else 1.0)

        w = _read_num(parent_obj, W_KEYS)
        h = _read_num(parent_obj, H_KEYS)
        if w is None and isinstance(parent_obj, dict):
            for rk in ("bounds", "rect"):
                r = parent_obj.get(rk)
                if isinstance(r, dict) and "left" in r and "right" in r:
                    try:
                        w = abs(float(r["right"]) - float(r["left"]))
                    except (TypeError, ValueError):
                        pass
                if h is None and isinstance(r, dict) and "top" in r and "bottom" in r:
                    try:
                        h = abs(float(r["bottom"]) - float(r["top"]))
                    except (TypeError, ValueError):
                        pass

        fx = _extract_stroke_shadow(parent_obj)
        opacity = _normalize_opacity(_read_num(parent_obj, OPACITY_KEYS))

        layers_list.append({
            "id": len(layers_list),
            "path": list(path),
            "parent_path": list(parent_path),
            "text": txt,
            "orig_text": txt,
            "x": _read_num(parent_obj, X_KEYS),
            "y": _read_num(parent_obj, Y_KEYS),
            "width": w,
            "height": h,
            "size": _read_num(parent_obj, SIZE_KEYS),
            "scale_x": scale_x,
            "scale_y": scale_y,
            "rotation": _read_num(parent_obj, ROT_KEYS) or 0.0,
            "align": _read_align(parent_obj),
            "color": color_raw,
            "opacity": opacity,
            "bold": bold,
            "italic": italic,
            "all_caps": all_caps,
            "visible": visible,
            "line_spacing": _read_num(parent_obj, LINE_SPACING_KEYS),
            "letter_spacing": _read_num(parent_obj, LETTER_SPACING_KEYS),
            "font_key": font_key,
            "font_val": font_val,
            **fx,
        })

    def walk(node, path, parent_obj=None, parent_path=None):
        if isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, path + [idx], node, path)
            return

        if isinstance(node, dict):
            is_non_text = _is_non_text_object(node)

            # Pick at most ONE primary Tier-1 text key on this dict object
            matched_tier1_key = None
            if not is_non_text:
                low_map = {k.lower(): k for k in node.keys()}
                for tk in TEXT_KEYS_ORDERED:
                    orig_k = low_map.get(tk)
                    if orig_k is not None:
                        v = node[orig_k]
                        if isinstance(v, str) and _is_human_readable_text(v):
                            make_entry(tier1_layers, path + [orig_k], node, path, v)
                            matched_tier1_key = orig_k
                            break

            for k, v in node.items():
                if k == matched_tier1_key:
                    continue
                if isinstance(v, str):
                    if not matched_tier1_key and not is_non_text and _is_human_readable_text(v):
                        if not re.search(
                            r"(font|path|file|img|image|src|uri|url|id|uuid|type|mode|align|style|color|grad|version|package|layer_?name|name_id)",
                            k,
                            re.I,
                        ):
                            make_entry(tier2_layers, path + [k], node, path, v)
                elif isinstance(v, (dict, list)):
                    walk(v, path + [k], node, path)
            return

        if isinstance(node, str) and parent_path is not None and _is_human_readable_text(node):
            make_entry(tier2_layers, path, parent_obj, parent_path, node)

    walk(root, [])

    chosen = tier1_layers if tier1_layers else tier2_layers
    for i, item in enumerate(chosen):
        item["id"] = i
    return chosen


def _extract_canvas_meta(root) -> dict:
    meta = {
        "width": None,
        "height": None,
        "bg_image": None,
        "bg_color": None,
    }
    if not isinstance(root, dict):
        return meta

    meta["width"] = _read_num(root, ("canvasWidth", "imageWidth", "bgWidth", "projectWidth", "viewWidth", "width"))
    meta["height"] = _read_num(root, ("canvasHeight", "imageHeight", "bgHeight", "projectHeight", "viewHeight", "height"))

    for bk in ("background", "bg", "canvas", "project", "settings", "meta"):
        sub = root.get(bk)
        if isinstance(sub, dict):
            if meta["width"] is None:
                meta["width"] = _read_num(sub, ("canvasWidth", "imageWidth", "width", "w"))
            if meta["height"] is None:
                meta["height"] = _read_num(sub, ("canvasHeight", "imageHeight", "height", "h"))
            if meta["bg_image"] is None:
                for ik in ("image", "bgImage", "backgroundImage", "imagePath", "path", "src", "file"):
                    if isinstance(sub.get(ik), str) and sub[ik].strip():
                        meta["bg_image"] = sub[ik].strip()
                        break
            if meta["bg_color"] is None:
                for ck in ("color", "bgColor", "backgroundColor"):
                    if ck in sub and sub[ck] is not None:
                        meta["bg_color"] = sub[ck]
                        break

    if meta["bg_image"] is None:
        for ik in ("bgImage", "backgroundImage", "bgPath", "background"):
            if isinstance(root.get(ik), str) and root[ik].strip():
                meta["bg_image"] = root[ik].strip()
                break
    if meta["bg_color"] is None:
        for ck in ("bgColor", "backgroundColor", "canvasColor"):
            if ck in root and root[ck] is not None:
                meta["bg_color"] = root[ck]
                break

    return meta


def _match_zip_entry(ref: str, files: dict[str, bytes]) -> str | None:
    if not ref:
        return None
    norm = ref.replace("\\", "/").lstrip("/")
    if norm in files:
        return norm
    base = os.path.basename(norm).lower()
    if not base:
        return None
    for k in files.keys():
        if os.path.basename(k.replace("\\", "/")).lower() == base:
            return k
    return None


def _extract_image_layers(root, files: dict[str, bytes], bg_entry: str | None = None) -> list[dict]:
    """Extract foreground image/sticker layers referenced in JSON."""
    img_layers = []
    seen_paths = set()

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return

        matched_entry = None
        for k in ("image", "imagePath", "imgPath", "src", "file", "path", "sticker", "bitmap", "asset"):
            v = node.get(k)
            if isinstance(v, str) and v.strip():
                entry = _match_zip_entry(v.strip(), files)
                if entry and entry != bg_entry and not _is_preview_entry(entry) and detect_image_mime(files[entry], entry):
                    matched_entry = entry
                    break

        if matched_entry:
            x = _read_num(node, X_KEYS)
            y = _read_num(node, Y_KEYS)
            w = _read_num(node, W_KEYS)
            h = _read_num(node, H_KEYS)
            if x is not None or y is not None or w is not None:
                key = (matched_entry, x, y, w, h)
                if key not in seen_paths:
                    seen_paths.add(key)
                    scale_base = _read_num(node, SCALE_KEYS)
                    sx = _read_num(node, SCALEX_KEYS)
                    sy = _read_num(node, SCALEY_KEYS)
                    vis = _read_bool(node, ("visible", "isVisible", "enabled"), default=True)
                    hid = _read_bool(node, ("hidden", "isHidden"), default=False)
                    img_layers.append({
                        "entry_name": matched_entry,
                        "x": x,
                        "y": y,
                        "width": w,
                        "height": h,
                        "scale_x": sx if sx is not None else (scale_base if scale_base is not None else 1.0),
                        "scale_y": sy if sy is not None else (scale_base if scale_base is not None else 1.0),
                        "rotation": _read_num(node, ROT_KEYS) or 0.0,
                        "opacity": _normalize_opacity(_read_num(node, OPACITY_KEYS)),
                        "visible": bool(vis) and not bool(hid),
                    })

        for v in node.values():
            if isinstance(v, (dict, list)):
                walk(v)

    walk(root)
    return img_layers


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


def _estimate_coord_space(layers: list[dict], canvas_meta: dict | None = None) -> tuple[float, float, str]:
    """Estimate coordinate space (max_x, max_y, mode: 'norm'|'pct'|'px')."""
    xs = [l["x"] for l in layers if l.get("x") is not None]
    ys = [l["y"] for l in layers if l.get("y") is not None]
    if not xs or not ys:
        cw = (canvas_meta or {}).get("width") or 1080.0
        ch = (canvas_meta or {}).get("height") or 1080.0
        return (float(cw), float(ch), "px")

    max_x = max(abs(v) for v in xs)
    max_y = max(abs(v) for v in ys)
    if max_x <= 1.05 and max_y <= 1.05:
        return (1.0, 1.0, "norm")
    if max_x <= 100.5 and max_y <= 100.5 and (not canvas_meta or not canvas_meta.get("width")):
        return (100.0, 100.0, "pct")

    cw = (canvas_meta or {}).get("width") or max(max_x * 1.15, 720.0)
    ch = (canvas_meta or {}).get("height") or max(max_y * 1.15, 720.0)
    return (float(cw), float(ch), "px")


def _find_adjacent_layer(
    label: dict,
    layers: list[dict],
    direction: str,
    coord_space: tuple[float, float, str],
    used_ids: set[int],
    filter_fn=None,
):
    if label.get("x") is None or label.get("y") is None:
        return None

    span_x, span_y, mode = coord_space
    if mode == "norm":
        row_tol = 0.045
        col_tol = 0.18
        max_dy = 0.14
    elif mode == "pct":
        row_tol = 4.5
        col_tol = 18.0
        max_dy = 14.0
    else:
        base_sz = label.get("size") or (span_y * 0.03)
        row_tol = max(base_sz * 1.6, span_y * 0.045)
        col_tol = max(base_sz * 5.0, span_x * 0.18)
        max_dy = max(base_sz * 4.5, span_y * 0.14)

    cands = []
    lx, ly = label["x"], label["y"]

    for other in layers:
        if other["id"] == label["id"] or other["id"] in used_ids:
            continue
        if other.get("x") is None or other.get("y") is None:
            continue
        if filter_fn and not filter_fn(other["text"]):
            continue

        ox, oy = other["x"], other["y"]
        dx = ox - lx
        dy = oy - ly

        if direction == "right":
            if abs(dy) <= row_tol and dx > 0:
                cands.append((dx + abs(dy) * 3.0, other))
        elif direction == "left":
            if abs(dy) <= row_tol and dx < 0:
                cands.append((abs(dx) + abs(dy) * 3.0, other))
        elif direction == "below":
            if 0 < dy <= max_dy and abs(dx) <= col_tol:
                cands.append((dy + abs(dx) * 2.0, other))
        elif direction == "any":
            if abs(dy) <= row_tol:
                cands.append((abs(dx) + abs(dy) * 3.0, other))

    if not cands:
        return None
    cands.sort(key=lambda pair: pair[0])
    return cands[0][1]


def _looks_like_english_person_name(text: str) -> bool:
    s = text.strip()
    if not s or len(s) < 3 or len(s) > 60:
        return False
    if DATE_REGEX.search(s) or re.search(r"\d", s):
        return False
    if re.search(r"[\u0600-\u06FF\u0980-\u09FF]", s):
        return False
    words = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", s)
    if not (1 <= len(words) <= 5):
        return False
    low_words = [w.lower() for w in words]
    if any(w in STATIC_NAME_BLOCKLIST for w in low_words):
        return False
    return len(words) >= 2


def _looks_like_arabic_person_name(text: str) -> bool:
    s = text.strip()
    if not s or len(s) < 3 or len(s) > 60:
        return False
    if not re.search(r"[\u0600-\u06FF]", s):
        return False
    if re.search(r"\d", s):
        return False
    if any(b in s for b in STATIC_ARABIC_BLOCKLIST):
        return False
    words = [w for w in re.split(r"\s+", s) if re.search(r"[\u0600-\u06FF]", w)]
    return 1 <= len(words) <= 5


def _extract_year_from_date(text: str) -> int | None:
    m = re.search(r"\b(19\d{2}|20\d{2})\b", text)
    if m:
        return int(m.group(1))
    return None


def _is_near_issue_expiry_label(layer: dict, layers: list[dict], coord_space: tuple[float, float, str]) -> bool:
    if ISSUE_EXPIRY_LABEL_RE.search(layer["text"]):
        return True
    if layer.get("x") is None or layer.get("y") is None:
        return False
    span_x, span_y, mode = coord_space
    tol_y = 0.08 if mode == "norm" else (8.0 if mode == "pct" else max(span_y * 0.08, 60.0))
    tol_x = 0.25 if mode == "norm" else (25.0 if mode == "pct" else max(span_x * 0.25, 180.0))
    for other in layers:
        if other["id"] == layer["id"]:
            continue
        if other.get("x") is None or other.get("y") is None:
            continue
        if ISSUE_EXPIRY_LABEL_RE.search(other["text"]):
            dy = layer["y"] - other["y"]
            dx = abs(layer["x"] - other["x"])
            if -tol_y * 0.5 <= dy <= tol_y and dx <= tol_x:
                return True
    return False


def detect_core_fields(layers: list[dict], canvas_meta: dict | None = None) -> dict:
    result = {"name_en": None, "dob": None, "name_ar": None}
    if not layers:
        return result

    coord_space = _estimate_coord_space(layers, canvas_meta)
    used_ids: set[int] = set()

    # --- 1. English Name ---
    name_inline_re = re.compile(
        r"^(\s*(?:(?:full|holder(?:'s)?|student|candidate|member|card\s*holder(?:'s)?|employee|applicant)\s+)?name\s*[:\-]\s*)(.+)$",
        re.I,
    )
    name_label_re = re.compile(
        r"^\s*(?:(?:full|holder(?:'s)?|student|candidate|member|card\s*holder(?:'s)?|employee|applicant)\s+)?name\s*[:\-]?\s*$",
        re.I,
    )
    not_rel_name_re = re.compile(r"\b(?:father|mother|spouse|husband|wife|school|college|company|bank|org)\b", re.I)

    for layer in layers:
        t = layer["text"]
        if not_rel_name_re.search(t):
            continue
        m = name_inline_re.match(t)
        if m and re.search(r"[A-Za-z]", m.group(2)):
            result["name_en"] = {
                "layer_id": layer["id"],
                "prefix": m.group(1),
                "current": m.group(2).strip(),
                "confidence": "high",
            }
            used_ids.add(layer["id"])
            break
        if name_label_re.match(t):
            adj = (
                _find_adjacent_layer(layer, layers, "right", coord_space, used_ids, lambda s: bool(re.search(r"[A-Za-z]{2,}", s)) and not DATE_REGEX.search(s))
                or _find_adjacent_layer(layer, layers, "below", coord_space, used_ids, lambda s: bool(re.search(r"[A-Za-z]{2,}", s)) and not DATE_REGEX.search(s))
            )
            if adj:
                result["name_en"] = {
                    "layer_id": adj["id"],
                    "prefix": "",
                    "current": adj["text"].strip(),
                    "confidence": "high",
                }
                used_ids.add(adj["id"])
                break

    if not result["name_en"]:
        for layer in layers:
            if layer["id"] in used_ids:
                continue
            if _looks_like_english_person_name(layer["text"]):
                result["name_en"] = {
                    "layer_id": layer["id"],
                    "prefix": "",
                    "current": layer["text"].strip(),
                    "confidence": "medium",
                }
                used_ids.add(layer["id"])
                break

    # --- 2. Date of Birth ---
    dob_inline_re = re.compile(
        r"^(\s*(?:date\s*(?:of|f)?\s*birth|d\.?\s*o\.?\s*b\.?|birth\s*date|born|জন্ম\s*তারিখ|تاريخ\s*الميلاد)\s*[:\-]\s*)(.+)$",
        re.I,
    )
    dob_label_re = re.compile(
        r"^\s*(?:date\s*(?:of|f)?\s*birth|d\.?\s*o\.?\s*b\.?|birth\s*date|born|জন্ম\s*তারিখ|تاريخ\s*الميلاد)\s*[:\-]?\s*$",
        re.I,
    )

    for layer in layers:
        if layer["id"] in used_ids:
            continue
        t = layer["text"]
        m = dob_inline_re.match(t)
        if m:
            result["dob"] = {
                "layer_id": layer["id"],
                "prefix": m.group(1),
                "current": m.group(2).strip(),
                "confidence": "high",
            }
            used_ids.add(layer["id"])
            break
        if dob_label_re.match(t):
            has_date_or_digit = lambda s: bool(DATE_REGEX.search(s) or re.search(r"\d{2,4}", s))
            adj = (
                _find_adjacent_layer(layer, layers, "right", coord_space, used_ids, has_date_or_digit)
                or _find_adjacent_layer(layer, layers, "below", coord_space, used_ids, has_date_or_digit)
                or _find_adjacent_layer(layer, layers, "left", coord_space, used_ids, has_date_or_digit)
            )
            if adj:
                result["dob"] = {
                    "layer_id": adj["id"],
                    "prefix": "",
                    "current": adj["text"].strip(),
                    "confidence": "high",
                }
                used_ids.add(adj["id"])
                break

    if not result["dob"]:
        date_cands = []
        for layer in layers:
            if layer["id"] in used_ids:
                continue
            m = DATE_REGEX.search(layer["text"])
            if not m:
                continue
            near_ie = _is_near_issue_expiry_label(layer, layers, coord_space)
            year = _extract_year_from_date(layer["text"])
            # Prefer non-issue/expiry dates and earlier (birth) years
            score = 0
            if not near_ie:
                score += 100
            if year is not None and 1940 <= year <= 2020:
                score += 50
            elif year is not None and year > 2020:
                score -= 20
            date_cands.append((score, layer, m))

        if date_cands:
            date_cands.sort(key=lambda item: item[0], reverse=True)
            _, best_layer, match = date_cands[0]
            full_t = best_layer["text"]
            prefix = full_t[: match.start()] if match.start() > 0 else ""
            result["dob"] = {
                "layer_id": best_layer["id"],
                "prefix": prefix,
                "current": full_t[match.start() :].strip(),
                "confidence": "medium",
            }
            used_ids.add(best_layer["id"])

    # --- 3. Arabic Name ---
    ar_inline_re = re.compile(r"^(\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]\s*)(.+)$")
    ar_label_re = re.compile(r"^\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]?\s*$")
    has_ar = lambda s: bool(re.search(r"[\u0600-\u06FF]", s))

    for layer in layers:
        if layer["id"] in used_ids:
            continue
        t = layer["text"]
        if "الأب" in t or "الأم" in t:
            continue
        m = ar_inline_re.match(t)
        if m and has_ar(m.group(2)):
            result["name_ar"] = {
                "layer_id": layer["id"],
                "prefix": m.group(1),
                "current": m.group(2).strip(),
                "confidence": "high",
            }
            used_ids.add(layer["id"])
            break
        if ar_label_re.match(t):
            adj = (
                _find_adjacent_layer(layer, layers, "left", coord_space, used_ids, has_ar)
                or _find_adjacent_layer(layer, layers, "below", coord_space, used_ids, has_ar)
                or _find_adjacent_layer(layer, layers, "any", coord_space, used_ids, has_ar)
            )
            if adj:
                result["name_ar"] = {
                    "layer_id": adj["id"],
                    "prefix": "",
                    "current": adj["text"].strip(),
                    "confidence": "high",
                }
                used_ids.add(adj["id"])
                break

    if not result["name_ar"]:
        for layer in layers:
            if layer["id"] in used_ids:
                continue
            if _looks_like_arabic_person_name(layer["text"]) and not ar_label_re.match(layer["text"]):
                result["name_ar"] = {
                    "layer_id": layer["id"],
                    "prefix": "",
                    "current": layer["text"].strip(),
                    "confidence": "medium",
                }
                used_ids.add(layer["id"])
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
    canvas_meta = _extract_canvas_meta(preset_json)
    layers = _extract_text_layers(preset_json)

    photos = []
    preview_photos = []
    for entry_name, data in files.items():
        if entry_name == preset_name:
            continue
        if re.search(r"\.(ttf|otf|woff2?|plp|json|txt)$", entry_name, re.I):
            continue
        info = detect_image_mime(data, entry_name)
        if info:
            ext, mime = info
            w, h = 0, 0
            try:
                with Image.open(io.BytesIO(data)) as im:
                    w, h = im.size
            except Exception:
                pass
            item = {
                "entry_name": entry_name,
                "ext": ext,
                "mime": mime,
                "size": len(data),
                "width": w,
                "height": h,
                "is_preview": _is_preview_entry(entry_name),
            }
            if item["is_preview"]:
                preview_photos.append(item)
            else:
                photos.append(item)

    # Only include preview entries if no real images exist
    effective_photos = photos if photos else preview_photos
    for idx, p in enumerate(effective_photos, start=1):
        p["index"] = idx

    return {
        "preset_name": preset_name,
        "preset_json": preset_json,
        "canvas_meta": canvas_meta,
        "layers": layers,
        "photos": effective_photos,
        "all_photos": photos + preview_photos,
        "auto_detected": detect_core_fields(layers, canvas_meta),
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


def _convert_replacement_image(img_bytes: bytes, target_entry: str, orig_bytes: bytes) -> bytes:
    """Keep replacement image at full resolution while matching target image format cleanly."""
    target_info = detect_image_mime(orig_bytes, target_entry)
    src_info = detect_image_mime(img_bytes, "")
    if not target_info or not src_info or target_info[0] == src_info[0]:
        return img_bytes

    try:
        im = Image.open(io.BytesIO(img_bytes))
        out = io.BytesIO()
        ext = target_info[0]
        if ext == "png":
            im.convert("RGBA").save(out, format="PNG", compress_level=6)
        elif ext == "jpg":
            im.convert("RGB").save(out, format="JPEG", quality=98, subsampling=0)
        elif ext == "webp":
            im.convert("RGBA").save(out, format="WEBP", quality=98, lossless=True)
        else:
            return img_bytes
        return out.getvalue()
    except Exception:
        return img_bytes


def repack_plp(
    original_plp_bytes: bytes,
    session: dict,
    photo_replacements: dict[str, bytes],
    font_replacements: dict[int, tuple[str, bytes]],
) -> bytes:
    compress_map = {}
    with zipfile.ZipFile(io.BytesIO(original_plp_bytes), "r") as zf:
        files = {}
        for info in zf.infolist():
            if info.filename.endswith("/"):
                continue
            files[info.filename] = zf.read(info.filename)
            compress_map[info.filename] = info.compress_type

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
        compress_map[arc_path] = zipfile.ZIP_DEFLATED
        parent = _get_by_path(preset_json, layer["parent_path"])
        if isinstance(parent, dict):
            parent[layer["font_key"] or "font"] = arc_path

    for entry_name, img_bytes in photo_replacements.items():
        if entry_name in files:
            files[entry_name] = _convert_replacement_image(img_bytes, entry_name, files[entry_name])

    files[preset_name] = json.dumps(preset_json, ensure_ascii=False).encode("utf-8")

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in files.items():
            ctype = compress_map.get(name, zipfile.ZIP_DEFLATED)
            zf.writestr(name, data, compress_type=ctype)
    return out.getvalue()


def _find_embedded_font_bytes(font_val: str | None, files: dict[str, bytes]) -> bytes | None:
    if not font_val:
        return None
    if font_val in files:
        return files[font_val]
    base = os.path.basename(font_val.replace("\\", "/")).lower()
    if not base:
        return None
    for k, data in files.items():
        if os.path.basename(k.replace("\\", "/")).lower() == base:
            return data
    return None


def _has_raqm() -> bool:
    try:
        return bool(pil_features.check("raqm"))
    except Exception:
        return False


def _load_pil_font(
    is_arabic: bool,
    is_bengali: bool,
    size: int,
    custom_bytes: bytes | None = None,
    bold: bool = False,
):
    size = max(12, int(round(size or 36)))
    if custom_bytes:
        try:
            return ImageFont.truetype(io.BytesIO(custom_bytes), size=size)
        except Exception:
            pass

    if is_arabic:
        font_id = "cairo_bold"
    elif is_bengali:
        font_id = "noto_bn_bold"
    else:
        font_id = "roboto_bold"

    fmeta = get_font_by_id(font_id)
    if fmeta:
        try:
            return ImageFont.truetype(io.BytesIO(fetch_font_bytes(fmeta)), size=size)
        except Exception:
            pass

    fallbacks = (
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf" if is_arabic else "",
        "/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf" if is_bengali else "",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    )
    for fb in fallbacks:
        if fb and os.path.exists(fb):
            try:
                return ImageFont.truetype(fb, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _select_background_canvas(parsed: dict) -> tuple[Image.Image, str | None, float, float]:
    """Select the real background image (skipping low-res thumbnails) and return (image, bg_entry, ref_w, ref_h)."""
    files = parsed["files"]
    canvas_meta = parsed.get("canvas_meta") or {}
    bg_entry = _match_zip_entry(canvas_meta.get("bg_image") or "", files)

    canvas = None
    chosen_entry = None

    # 1. Explicit JSON background reference
    if bg_entry and detect_image_mime(files[bg_entry], bg_entry):
        try:
            canvas = Image.open(io.BytesIO(files[bg_entry])).convert("RGBA")
            chosen_entry = bg_entry
        except Exception:
            canvas = None

    # 2. Largest non-preview image
    if canvas is None:
        best_area = 0
        for p in parsed["photos"]:
            if p.get("is_preview"):
                continue
            try:
                im = Image.open(io.BytesIO(files[p["entry_name"]])).convert("RGBA")
                area = im.width * im.height
                if area > best_area:
                    best_area = area
                    canvas = im
                    chosen_entry = p["entry_name"]
            except Exception:
                continue

    # 3. Solid background from JSON canvas metadata if no background image exists
    if canvas is None and canvas_meta.get("width") and canvas_meta.get("height"):
        cw = max(100, int(round(canvas_meta["width"])))
        ch = max(100, int(round(canvas_meta["height"])))
        bg_rgba = _android_int_to_rgba(canvas_meta.get("bg_color"), default=(255, 255, 255, 255))
        canvas = Image.new("RGBA", (cw, ch), bg_rgba)

    # 4. Last-resort fallback: preview image or 1920x1080 canvas
    if canvas is None:
        for p in parsed.get("all_photos", []):
            try:
                canvas = Image.open(io.BytesIO(files[p["entry_name"]])).convert("RGBA")
                chosen_entry = p["entry_name"]
                break
            except Exception:
                continue
    if canvas is None:
        canvas = Image.new("RGBA", (1920, 1080), (255, 255, 255, 255))

    ref_w = float(canvas_meta.get("width") or canvas.width)
    ref_h = float(canvas_meta.get("height") or canvas.height)
    return canvas, chosen_entry, ref_w, ref_h


def _map_coord(val: float, ref_span: float, out_span: float, mode: str) -> float:
    if mode == "norm":
        return val * out_span
    if mode == "pct":
        return (val / 100.0) * out_span
    if ref_span > 0:
        return (val / ref_span) * out_span
    return val


def _shape_text_line(line: str, is_arabic: bool) -> str:
    if not line:
        return ""
    if is_arabic:
        try:
            return get_display(arabic_reshaper.reshape(line))
        except Exception:
            return line
    return line


def _draw_text_layer(
    canvas: Image.Image,
    layer: dict,
    orig_layer: dict | None,
    files: dict[str, bytes],
    font_replacements: dict[int, tuple[str, bytes]],
    ref_w: float,
    ref_h: float,
    coord_mode: str,
):
    if not layer.get("visible", True):
        return
    txt = layer.get("text") or ""
    if not txt.strip():
        return
    if layer.get("all_caps"):
        txt = txt.upper()

    is_ar = bool(re.search(r"[\u0600-\u06FF]", txt))
    is_bn = bool(re.search(r"[\u0980-\u09FF]", txt))

    custom_font_bytes = None
    if layer["id"] in font_replacements:
        custom_font_bytes = font_replacements[layer["id"]][1]
    else:
        custom_font_bytes = _find_embedded_font_bytes(layer.get("font_val"), files)

    out_w, out_h = canvas.size
    scale_x_canvas = out_w / max(1.0, ref_w)
    scale_y_canvas = out_h / max(1.0, ref_h)
    avg_canvas_scale = (scale_x_canvas + scale_y_canvas) * 0.5

    raw_size = float(layer.get("size") or 36.0)
    layer_scale = max(0.25, float(layer.get("scale_y", 1.0) or 1.0))
    font_px = max(14, int(round(raw_size * layer_scale * avg_canvas_scale)))

    font = _load_pil_font(is_ar, is_bn, font_px, custom_font_bytes, bold=bool(layer.get("bold")))

    # Smart auto-fit: if text was edited and grew significantly wider than original box, scale font down cleanly
    lines = txt.splitlines() or [txt]
    shaped_lines = [_shape_text_line(ln, is_ar) for ln in lines]

    tmp_draw = ImageDraw.Draw(canvas)
    target_max_w = None
    if layer.get("width") and layer["width"] > 0:
        target_max_w = _map_coord(layer["width"], ref_w, out_w, coord_mode) * max(0.5, float(layer.get("scale_x", 1.0) or 1.0))
    elif orig_layer and orig_layer.get("orig_text") and orig_layer["orig_text"] != layer["text"]:
        orig_lines = orig_layer["orig_text"].splitlines() or [orig_layer["orig_text"]]
        orig_w = max(tmp_draw.textlength(_shape_text_line(ol, is_ar), font=font) for ol in orig_lines)
        if orig_w > 40:
            target_max_w = max(orig_w * 1.18, out_w * 0.28)

    if target_max_w and target_max_w > 40:
        cur_max_w = max(tmp_draw.textlength(sl, font=font) for sl in shaped_lines)
        if cur_max_w > target_max_w:
            ratio = max(0.58, target_max_w / cur_max_w)
            font_px = max(12, int(round(font_px * ratio)))
            font = _load_pil_font(is_ar, is_bn, font_px, custom_font_bytes, bold=bool(layer.get("bold")))

    # Compute target position
    if layer.get("x") is not None:
        x = _map_coord(layer["x"], ref_w, out_w, coord_mode)
    else:
        x = out_w * 0.05

    if layer.get("y") is not None:
        y = _map_coord(layer["y"], ref_h, out_h, coord_mode)
    else:
        y = out_h * 0.05 + layer["id"] * (font_px * 1.45)

    # Keep inside canvas bounds safely
    x = max(4.0, min(float(out_w - 4), x))
    y = max(4.0, min(float(out_h - 4), y))

    align = layer.get("align")
    if not align:
        align = "right" if is_ar else "left"

    r, g, b, a = _android_int_to_rgba(layer.get("color"))
    a = int(round(a * float(layer.get("opacity", 1.0))))
    fill_rgba = (r, g, b, max(0, min(255, a)))

    stroke_w = 0
    stroke_fill = None
    if layer.get("stroke_enabled") and layer.get("stroke_width", 0) > 0:
        stroke_w = max(1, int(round(layer["stroke_width"] * avg_canvas_scale)))
        stroke_fill = _android_int_to_rgba(layer.get("stroke_color"), default=(0, 0, 0, 255))

    line_gap = int(round(font_px * 0.25))
    if layer.get("line_spacing") is not None:
        line_gap = int(round(float(layer["line_spacing"]) * avg_canvas_scale))

    # Measure total text block
    line_metrics = []
    max_line_w = 0
    total_h = 0
    for sl in shaped_lines:
        bbox = tmp_draw.textbbox((0, 0), sl, font=font, stroke_width=stroke_w)
        lw = max(1, bbox[2] - bbox[0])
        lh = max(font_px, bbox[3] - bbox[1])
        line_metrics.append((sl, lw, lh, bbox[0], bbox[1]))
        max_line_w = max(max_line_w, lw)
        total_h += lh
    total_h += line_gap * max(0, len(line_metrics) - 1)

    pad = max(24, stroke_w * 3 + int(round((layer.get("shadow_radius") or 0) * avg_canvas_scale * 2)))
    box_w = int(math.ceil(max_line_w)) + pad * 2
    box_h = int(math.ceil(total_h)) + pad * 2
    layer_img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    ldraw = ImageDraw.Draw(layer_img)

    # Draw shadow if enabled
    if layer.get("shadow_enabled"):
        sh_img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        sh_draw = ImageDraw.Draw(sh_img)
        sh_col = _android_int_to_rgba(layer.get("shadow_color"), default=(0, 0, 0, 160))
        sdx = float(layer.get("shadow_dx") or 0.0) * avg_canvas_scale
        sdy = float(layer.get("shadow_dy") or 0.0) * avg_canvas_scale
        cy_sh = pad
        for sl, lw, lh, bx0, by0 in line_metrics:
            if align == "center":
                lx_sh = pad + (max_line_w - lw) / 2.0 - bx0 + sdx
            elif align == "right":
                lx_sh = pad + (max_line_w - lw) - bx0 + sdx
            else:
                lx_sh = pad - bx0 + sdx
            sh_draw.text((lx_sh, cy_sh - by0 + sdy), sl, font=font, fill=sh_col)
            cy_sh += lh + line_gap
        blur_r = max(1.0, float(layer.get("shadow_radius") or 3.0) * avg_canvas_scale)
        sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=blur_r))
        layer_img = Image.alpha_composite(layer_img, sh_img)
        ldraw = ImageDraw.Draw(layer_img)

    # Draw crisp main text
    cy = pad
    for sl, lw, lh, bx0, by0 in line_metrics:
        if align == "center":
            lx = pad + (max_line_w - lw) / 2.0 - bx0
        elif align == "right":
            lx = pad + (max_line_w - lw) - bx0
        else:
            lx = pad - bx0
        ldraw.text(
            (lx, cy - by0),
            sl,
            font=font,
            fill=fill_rgba,
            stroke_width=stroke_w,
            stroke_fill=stroke_fill,
        )
        cy += lh + line_gap

    rotation = float(layer.get("rotation") or 0.0)
    if abs(rotation) > 0.1:
        layer_img = layer_img.rotate(-rotation, resample=Image.Resampling.BICUBIC, expand=True)

    # Anchor placement on canvas
    if align == "center":
        paste_x = int(round(x - layer_img.width / 2.0))
    elif align == "right":
        paste_x = int(round(x - layer_img.width + pad))
    else:
        paste_x = int(round(x - pad))
    paste_y = int(round(y - pad))

    canvas.alpha_composite(layer_img, (paste_x, paste_y))


def render_plp_to_png_info(
    edited_plp_bytes: bytes,
    session: dict,
    font_replacements: dict[int, tuple[str, bytes]],
    resolution_mode: str = "hd",
) -> tuple[bytes, int, int]:
    """Render edited .plp to crisp high-resolution PNG and return (png_bytes, width, height)."""
    parsed = parse_plp_bytes(edited_plp_bytes)
    files = parsed["files"]
    canvas_meta = parsed.get("canvas_meta") or {}

    base_canvas, bg_entry, ref_w, ref_h = _select_background_canvas(parsed)

    # Upscale to HD / Ultra HD target cleanly using LANCZOS
    target_long = RESOLUTION_TARGETS.get(resolution_mode, 2400)
    cur_long = max(base_canvas.width, base_canvas.height)
    upscale = 1.0
    if target_long > 0 and cur_long < target_long:
        upscale = min(3.5, target_long / float(cur_long))
    out_w = min(MAX_RENDER_DIM, int(round(base_canvas.width * upscale)))
    out_h = min(MAX_RENDER_DIM, int(round(base_canvas.height * upscale)))

    if (out_w, out_h) != base_canvas.size:
        canvas = base_canvas.resize((out_w, out_h), resample=Image.Resampling.LANCZOS)
        if upscale >= 1.25:
            # Gentle sharpening on upscaled raster background only (before vector text is drawn)
            rgb = canvas.convert("RGB").filter(ImageFilter.UnsharpMask(radius=1.0, percent=70, threshold=3))
            r_ch, g_ch, b_ch = rgb.split()
            _, _, _, a_ch = canvas.split()
            canvas = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
    else:
        canvas = base_canvas

    _, _, coord_mode = _estimate_coord_space(parsed["layers"], canvas_meta)

    # Composite foreground image/sticker layers if referenced in JSON
    img_layers = _extract_image_layers(parsed["preset_json"], files, bg_entry=bg_entry)
    for il in img_layers:
        if not il.get("visible", True):
            continue
        try:
            fg = Image.open(io.BytesIO(files[il["entry_name"]])).convert("RGBA")
        except Exception:
            continue

        if il.get("width") and il.get("height"):
            tw = max(4, int(round(_map_coord(il["width"], ref_w, out_w, coord_mode) * il["scale_x"])))
            th = max(4, int(round(_map_coord(il["height"], ref_h, out_h, coord_mode) * il["scale_y"])))
            fg = fg.resize((tw, th), resample=Image.Resampling.LANCZOS)
        elif upscale != 1.0 or il["scale_x"] != 1.0 or il["scale_y"] != 1.0:
            tw = max(4, int(round(fg.width * (out_w / max(1.0, ref_w)) * il["scale_x"])))
            th = max(4, int(round(fg.height * (out_h / max(1.0, ref_h)) * il["scale_y"])))
            fg = fg.resize((tw, th), resample=Image.Resampling.LANCZOS)

        if il.get("opacity", 1.0) < 0.99:
            alpha = fg.getchannel("A").point(lambda p: int(round(p * il["opacity"])))
            fg.putalpha(alpha)
        if abs(il.get("rotation", 0.0)) > 0.1:
            fg = fg.rotate(-il["rotation"], resample=Image.Resampling.BICUBIC, expand=True)

        ix = int(round(_map_coord(il["x"] or 0.0, ref_w, out_w, coord_mode)))
        iy = int(round(_map_coord(il["y"] or 0.0, ref_h, out_h, coord_mode)))
        canvas.alpha_composite(fg, (ix, iy))

    orig_layers = session.get("layers") or []
    for layer in parsed["layers"]:
        orig_layer = orig_layers[layer["id"]] if layer["id"] < len(orig_layers) else None
        _draw_text_layer(
            canvas=canvas,
            layer=layer,
            orig_layer=orig_layer,
            files=files,
            font_replacements=font_replacements,
            ref_w=ref_w,
            ref_h=ref_h,
            coord_mode=coord_mode,
        )

    out = io.BytesIO()
    canvas.save(out, format="PNG", compress_level=6, dpi=(300, 300))
    return out.getvalue(), out_w, out_h


def render_plp_to_png(
    edited_plp_bytes: bytes,
    session: dict,
    font_replacements: dict[int, tuple[str, bytes]],
    resolution_mode: str = "hd",
) -> bytes:
    png_bytes, _, _ = render_plp_to_png_info(
        edited_plp_bytes, session, font_replacements, resolution_mode=resolution_mode
    )
    return png_bytes
