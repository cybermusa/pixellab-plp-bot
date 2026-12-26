"""Full PixelLab (.plp) parser (native data.plab + generic schema), Smart Auto-Detector, Lossless Re-packer, and High-Resolution PNG Renderer."""

import io
import json
import math
import os
import re
import zipfile

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, features as pil_features

HAS_RAQM = bool(pil_features.check('raqm'))

from fonts import fetch_font_bytes, get_font_by_id

# Priority-ordered text keys for generic JSON schemas
TEXT_KEYS_ORDERED = (
    "texttextstring",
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
X_KEYS = ("shapeX", "x", "posX", "tx", "left", "translateX", "translationX", "cx", "centerX", "mX", "offsetX", "px", "xPercent", "relX")
Y_KEYS = ("shapeY", "y", "posY", "ty", "top", "translateY", "translationY", "cy", "centerY", "mY", "offsetY", "py", "yPercent", "relY")
W_KEYS = ("shapeWidth", "textMaxWidth", "width", "w", "boxWidth", "maxWidth", "mWidth", "textWidth")
H_KEYS = ("shapeHeight", "height", "h", "boxHeight", "maxHeight", "mHeight", "textHeight")
SIZE_KEYS = ("textTextSize", "textSize", "fontSize", "size", "mTextSize", "font_size", "s")
SCALE_KEYS = ("scale", "mScale")
SCALEX_KEYS = ("scaleX", "mScaleX", "sx")
SCALEY_KEYS = ("scaleY", "mScaleY", "sy")
ROT_KEYS = ("textRotation", "shapeRotation", "rotation", "angle", "rotate", "degree", "mRotation", "rot")
COLOR_KEYS = ("color", "textColor", "fillColor", "mColor", "c")
OPACITY_KEYS = ("textOpacity", "shapeOpacity", "opacity", "alpha", "mAlpha")
ALIGN_KEYS = ("textAlignment", "align", "alignment", "textAlign", "gravity", "mAlign")
LINE_SPACING_KEYS = ("textLineSpacing", "lineSpacing", "line_spacing", "lineHeight")
LETTER_SPACING_KEYS = ("textLetterSpacing", "letterSpacing", "letter_spacing", "spacing")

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
    r"(?:^|/)(?:preset|preview|thumb|thumbnail|icon|cover_thumb)(?:\.(?:png|jpe?g|webp))?$",
    re.I,
)

STATIC_NAME_BLOCKLIST = {
    "government", "republic", "people", "peoples", "national", "identity",
    "card", "ministry", "department", "authority", "signature", "passport",
    "license", "licence", "licenses", "licences", "driving", "certificate",
    "blood", "group", "nationality", "gender", "sex", "male", "female",
    "address", "village", "district", "division", "post", "office", "code",
    "issue", "issued", "expiry", "expires", "valid", "until", "date", "birth",
    "dob", "nid", "number", "no", "id", "bangladesh", "india", "pakistan",
    "saudi", "arabia", "kingdom", "emirates", "united", "arab", "states",
    "dubai", "abu", "dhabi", "philippines", "election", "commission", "holder",
    "student", "university", "college", "school", "company", "limited", "ltd",
    "inc", "official", "approved", "verified", "father", "mother", "spouse",
    "husband", "wife", "place",
}

STATIC_ARABIC_BLOCKLIST = (
    "الجمهورية", "بطاقة", "الهوية", "الوطنية", "وزارة", "المملكة",
    "دولة", "الإمارات", "العربية", "المتحدة", "رخصة", "قيادة",
    "تاريخ", "الميلاد", "الإصدار", "الاصدار", "الانتهاء", "الجنسية",
    "توقيع", "صالح", "رقم", "العنوان", "الجنس", "ذكر", "أنثى", "فصيلة",
    "جواز", "سفر", "شهادة", "الأب", "الأم", "مكان", "دبي", "فيلبيني",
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
    r"(?:الإصدار|الاصدار|الانتهاء|صالح)",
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
    return bool(PREVIEW_IMAGE_RE.search(entry_name.replace("\\", "/").lstrip("/")))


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
            # Android Gravity bitmask (PixelLab uses e.g. 8388659 = START|TOP, 17 = CENTER, 8388613 = END)
            if v > 10:
                horiz = v & 0x07
                if horiz == 1:
                    return "center"
                if horiz == 5:
                    return "right"
                return "left"
            if v == 1:
                return "center"
            if v == 2 or v == 5:
                return "right"
            if v == 0 or v == 3:
                return "left"
    return None


def _pick_dominant_interval(intervals_dict: dict, value_key: str):
    best_val = None
    best_span = -1
    for iv in intervals_dict.values():
        if not isinstance(iv, dict) or value_key not in iv:
            continue
        val = iv[value_key]
        if isinstance(val, str) and not val.strip():
            continue
        start = iv.get("textsIntervalsStart", 0)
        end = iv.get("textsIntervalsEnd", 0)
        try:
            span = max(0, int(end) - int(start))
        except Exception:
            span = 0
        if best_val is None or span > best_span:
            best_val = val
            best_span = span
    return best_val


def _find_font_field(obj: dict) -> tuple[str | None, str | None]:
    if not isinstance(obj, dict):
        return (None, None)
    # Native PixelLab interval font (pick interval with widest text coverage)
    ttf = obj.get("textTextFont")
    if isinstance(ttf, dict):
        val = _pick_dominant_interval(ttf, "textsIntervalsFont")
        if isinstance(val, str) and val.strip():
            return ("textTextFont", val.strip())
    for k in FONT_KEYS:
        if isinstance(obj.get(k), str) and obj[k].strip():
            return (k, obj[k].strip())
    return (None, None)


def _find_color_field(obj: dict):
    if not isinstance(obj, dict):
        return None
    # Native PixelLab interval color (pick interval with widest text coverage)
    ttc = obj.get("textTextColor")
    if isinstance(ttc, dict):
        val = _pick_dominant_interval(ttc, "textsIntervalsColor")
        if val is not None:
            return val
    for ck in COLOR_KEYS:
        if ck in obj:
            return obj[ck]
    return None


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
        s = val.strip()
        if re.fullmatch(r"-?\d+", s):
            val = int(s)
        else:
            s = s.lstrip("#")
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
    if val is None or val < 0:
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
    if re.search(r"\.(png|jpe?g|webp|ttf|otf|plp|json|xml|svg|gif|woff2?)$", low):
        return False
    if low.startswith(("http://", "https://", "/", "storage/", "emulated/", "fonts/", "images/", "data:", "content://", "file://")):
        return False
    if re.fullmatch(r"#?[0-9a-f]{6,8}", low):
        return False
    if re.fullmatch(r"[0-9a-f\-]{16,}", low):
        return False
    if re.fullmatch(r"[\d\.\-\+,]+", s) and not DATE_REGEX.search(s):
        return False
    if " " not in s and "_" in s and re.fullmatch(r"[A-Za-z0-9_]+", s):
        return False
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


def _is_pixellab_plab(root) -> bool:
    return isinstance(root, dict) and isinstance(root.get("objectsBundle"), dict)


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
        "bg_enabled": False,
        "bg_color": None,
        "bg_pad_l": 0.0,
        "bg_pad_r": 0.0,
        "bg_pad_t": 0.0,
        "bg_pad_b": 0.0,
        "bg_radius": 0.0,
    }
    if not isinstance(parent_obj, dict):
        return info

    # Native PixelLab stroke
    if "textStrokeEnabled" in parent_obj:
        if bool(parent_obj.get("textStrokeEnabled")):
            info["stroke_enabled"] = True
            info["stroke_width"] = float(_read_num(parent_obj, ("textStrokeWidth",)) or 2.0)
            info["stroke_color"] = parent_obj.get("textStrokeColor")
    else:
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

    # Native PixelLab outer shadow
    if "textOuterEnabled" in parent_obj:
        if bool(parent_obj.get("textOuterEnabled")):
            info["shadow_enabled"] = True
            info["shadow_radius"] = float(_read_num(parent_obj, ("textOuterRadius",)) or 4.0)
            info["shadow_dx"] = float(_read_num(parent_obj, ("textOuterDx",)) or 0.0)
            info["shadow_dy"] = float(_read_num(parent_obj, ("textOuterDy",)) or 0.0)
            info["shadow_color"] = parent_obj.get("textOuterColor")
    else:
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

    # Native PixelLab text background box
    if bool(parent_obj.get("textBgEnabled")):
        info["bg_enabled"] = True
        info["bg_color"] = parent_obj.get("textBgColor")
        info["bg_pad_l"] = float(_read_num(parent_obj, ("textBgPaddingLeft",)) or 0.0)
        info["bg_pad_r"] = float(_read_num(parent_obj, ("textBgPaddingRight",)) or 0.0)
        info["bg_pad_t"] = float(_read_num(parent_obj, ("textBgPaddingTop",)) or 0.0)
        info["bg_pad_b"] = float(_read_num(parent_obj, ("textBgPaddingBottom",)) or 0.0)
        info["bg_radius"] = float(_read_num(parent_obj, ("textBgBorderRadius",)) or 0.0)

    return info


def _build_text_layer_entry(idx: int, path: list, parent_obj: dict, parent_path: list, txt: str, obj_key: str | None = None, is_plab: bool = False) -> dict:
    font_key, font_val = _find_font_field(parent_obj)
    color_raw = _find_color_field(parent_obj)
    bold = False
    italic = False
    underline = False
    all_caps = False
    visible = True

    if isinstance(parent_obj, dict):
        style_str = str(parent_obj.get("style", "") or "").lower()
        tb = parent_obj.get("textBold")
        ti = parent_obj.get("textItalic")
        bold = (isinstance(tb, dict) and len(tb) > 0) or bool(_read_bool(parent_obj, ("bold", "isBold", "mBold"), default=False)) or ("bold" in style_str)
        italic = (isinstance(ti, dict) and len(ti) > 0) or bool(_read_bool(parent_obj, ("italic", "isItalic", "mItalic"), default=False)) or ("italic" in style_str)
        tu = parent_obj.get("textUnder")
        underline = (isinstance(tu, dict) and len(tu) > 0) or bool(_read_bool(parent_obj, ("underline", "isUnderline"), default=False))
        all_caps = bool(_read_bool(parent_obj, ("allCaps", "uppercase", "isAllCaps"), default=False))
        vis = _read_bool(parent_obj, ("visible", "isVisible", "enabled"), default=True)
        hid = _read_bool(parent_obj, ("objectHidden", "hidden", "isHidden"), default=False)
        visible = bool(vis) and not bool(hid)

    scale_base = _read_num(parent_obj, SCALE_KEYS)
    sx = _read_num(parent_obj, SCALEX_KEYS)
    sy = _read_num(parent_obj, SCALEY_KEYS)
    scale_x = sx if sx is not None else (scale_base if scale_base is not None else 1.0)
    scale_y = sy if sy is not None else (scale_base if scale_base is not None else 1.0)

    w = _read_num(parent_obj, W_KEYS)
    if w is not None and w <= 0:
        w = None
    h = _read_num(parent_obj, H_KEYS)
    if h is not None and h <= 0:
        h = None

    container_w = _read_num(parent_obj, ("shapeOldContainerWidth",))
    container_h = _read_num(parent_obj, ("shapeOldContainerHeight",))

    fx = _extract_stroke_shadow(parent_obj)
    opacity = _normalize_opacity(_read_num(parent_obj, OPACITY_KEYS))

    return {
        "id": idx,
        "obj_key": obj_key,
        "is_plab": is_plab,
        "path": list(path),
        "parent_path": list(parent_path),
        "text": txt,
        "orig_text": txt,
        "x": _read_num(parent_obj, X_KEYS),
        "y": _read_num(parent_obj, Y_KEYS),
        "width": w,
        "height": h,
        "container_w": container_w,
        "container_h": container_h,
        "size": _read_num(parent_obj, SIZE_KEYS),
        "scale_x": scale_x,
        "scale_y": scale_y,
        "rotation": _read_num(parent_obj, ROT_KEYS) or 0.0,
        "align": _read_align(parent_obj),
        "color": color_raw,
        "opacity": opacity,
        "bold": bold,
        "italic": italic,
        "underline": underline,
        "all_caps": all_caps,
        "visible": visible,
        "line_spacing": _read_num(parent_obj, LINE_SPACING_KEYS),
        "letter_spacing": _read_num(parent_obj, LETTER_SPACING_KEYS),
        "font_key": font_key,
        "font_val": font_val,
        **fx,
    }


def _extract_text_layers(root) -> list[dict]:
    # Fast, exact path for native PixelLab data.plab format
    if _is_pixellab_plab(root):
        bundle = root["objectsBundle"]
        order = root.get("objectsIds") if isinstance(root.get("objectsIds"), list) else list(bundle.keys())
        seen = set()
        ordered_keys = []
        for k in order:
            if k in bundle and k not in seen:
                ordered_keys.append(k)
                seen.add(k)
        for k in bundle.keys():
            if k not in seen:
                ordered_keys.append(k)
                seen.add(k)

        layers = []
        for k in ordered_keys:
            obj = bundle.get(k)
            if not isinstance(obj, dict):
                continue
            txt = obj.get("textTextString")
            if isinstance(txt, str) and txt.strip():
                layers.append(
                    _build_text_layer_entry(
                        idx=len(layers),
                        path=["objectsBundle", k, "textTextString"],
                        parent_obj=obj,
                        parent_path=["objectsBundle", k],
                        txt=txt,
                        obj_key=k,
                        is_plab=True,
                    )
                )
        return layers

    # Generic fallback for non-standard JSON schemas
    tier1_layers = []
    tier2_layers = []

    def walk(node, path, parent_obj=None, parent_path=None):
        if isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, path + [idx], node, path)
            return

        if isinstance(node, dict):
            is_non_text = _is_non_text_object(node)
            matched_tier1_key = None
            if not is_non_text:
                low_map = {k.lower(): k for k in node.keys()}
                for tk in TEXT_KEYS_ORDERED:
                    orig_k = low_map.get(tk)
                    if orig_k is not None:
                        v = node[orig_k]
                        if isinstance(v, str) and _is_human_readable_text(v):
                            tier1_layers.append(_build_text_layer_entry(len(tier1_layers), path + [orig_k], node, path, v))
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
                            tier2_layers.append(_build_text_layer_entry(len(tier2_layers), path + [k], node, path, v))
                elif isinstance(v, (dict, list)):
                    walk(v, path + [k], node, path)
            return

        if isinstance(node, str) and parent_path is not None and _is_human_readable_text(node):
            tier2_layers.append(_build_text_layer_entry(len(tier2_layers), path, parent_obj or {}, parent_path, node))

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
        "bg_crop": None,
        "bg_type": None,
        "bg_rotation": 0.0,
        "bg_photo_forced_dim": True,
        "bg_gradient": None,
        "is_plab": _is_pixellab_plab(root),
    }
    if not isinstance(root, dict):
        return meta

    meta["width"] = _read_num(root, ("bgWidth", "canvasWidth", "imageWidth", "projectWidth", "viewWidth", "width"))
    meta["height"] = _read_num(root, ("bgHeight", "canvasHeight", "imageHeight", "projectHeight", "viewHeight", "height"))
    meta["bg_type"] = root.get("bgType")
    meta["bg_crop"] = root.get("bgPhotoCrop") if isinstance(root.get("bgPhotoCrop"), dict) else None
    meta["bg_rotation"] = float(_read_num(root, ("bgRotation",)) or 0.0)
    if "bgPhotoForcedDim" in root:
        meta["bg_photo_forced_dim"] = bool(root.get("bgPhotoForcedDim"))
    if isinstance(root.get("bgGradientV2"), str):
        meta["bg_gradient"] = root.get("bgGradientV2")

    bg_src = root.get("bgPhotoSrc")
    if isinstance(bg_src, dict) and isinstance(bg_src.get("imgSrcPath"), str) and bg_src["imgSrcPath"].strip():
        meta["bg_image"] = bg_src["imgSrcPath"].strip()

    for bk in ("background", "bg", "canvas", "project", "settings", "meta"):
        sub = root.get(bk)
        if isinstance(sub, dict):
            if meta["width"] is None:
                meta["width"] = _read_num(sub, ("bgWidth", "canvasWidth", "imageWidth", "width", "w"))
            if meta["height"] is None:
                meta["height"] = _read_num(sub, ("bgHeight", "canvasHeight", "imageHeight", "height", "h"))
            if meta["bg_image"] is None:
                for ik in ("imgSrcPath", "image", "bgImage", "backgroundImage", "imagePath", "path", "src", "file"):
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
    norm = ref.replace("\\", "/")
    if norm in files:
        return norm
    stripped = norm.lstrip("/")
    if stripped in files:
        return stripped
    if "/" + stripped in files:
        return "/" + stripped
    base = os.path.basename(stripped).lower()
    if not base:
        return None
    for k in files.keys():
        if os.path.basename(k.replace("\\", "/")).lower() == base:
            return k
    return None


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
        score = len(layers) * 10
        if _is_pixellab_plab(parsed):
            score += 100
        if re.search(r"(data\.plab|preset|project|data|text)", n, re.I):
            score += 15
        if score > best_score:
            best_score = score
            best = (n, parsed)

    return best


def _estimate_coord_space(layers: list[dict], canvas_meta: dict | None = None) -> tuple[float, float, str]:
    # Native PixelLab layers carry exact container width/height per layer
    for l in layers:
        if l.get("container_w") and l.get("container_h"):
            return (float(l["container_w"]), float(l["container_h"]), "plab")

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
        row_tol = max(base_sz * 1.2, span_y * 0.04)
        col_tol = max(base_sz * 5.0, span_x * 0.18)
        max_dy = max(base_sz * 4.5, span_y * 0.14)

    cands = []
    lx, ly = label["x"], label["y"]

    for other in layers:
        if other["id"] == label["id"] or other["id"] in used_ids:
            continue
        if not other.get("visible", True):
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
    tol_y = 0.045 if mode == "norm" else (4.5 if mode == "pct" else max(span_y * 0.045, 22.0))
    for other in layers:
        if other["id"] == layer["id"] or not other.get("visible", True):
            continue
        if other.get("x") is None or other.get("y") is None:
            continue
        if ISSUE_EXPIRY_LABEL_RE.search(other["text"]):
            if abs(layer["y"] - other["y"]) <= tol_y:
                return True
    return False


def _find_duplicate_layer_ids(primary_id: int, value_text: str, layers: list[dict], used_ids: set[int]) -> list[int]:
    norm = " ".join(value_text.strip().split()).lower()
    if not norm or len(norm) < 3:
        return []
    extras = []
    for l in layers:
        if l["id"] == primary_id or l["id"] in used_ids or not l.get("visible", True):
            continue
        if " ".join(l["text"].strip().split()).lower() == norm:
            extras.append(l["id"])
            used_ids.add(l["id"])
    return extras


def detect_core_fields(layers: list[dict], canvas_meta: dict | None = None) -> dict:
    result = {"name_en": None, "dob": None, "name_ar": None}
    if not layers:
        return result

    visible_layers = [l for l in layers if l.get("visible", True)] or layers
    coord_space = _estimate_coord_space(visible_layers, canvas_meta)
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

    for layer in visible_layers:
        t = layer["text"]
        if not_rel_name_re.search(t):
            continue
        m = name_inline_re.match(t)
        if m and re.search(r"[A-Za-z]", m.group(2)):
            used_ids.add(layer["id"])
            val = m.group(2).strip()
            result["name_en"] = {
                "layer_id": layer["id"],
                "extra_layer_ids": _find_duplicate_layer_ids(layer["id"], val, visible_layers, used_ids),
                "prefix": m.group(1),
                "current": val,
                "confidence": "high",
            }
            break
        if name_label_re.match(t):
            adj = (
                _find_adjacent_layer(layer, visible_layers, "right", coord_space, used_ids, lambda s: bool(re.search(r"[A-Za-z]{2,}", s)) and not DATE_REGEX.search(s))
                or _find_adjacent_layer(layer, visible_layers, "below", coord_space, used_ids, lambda s: bool(re.search(r"[A-Za-z]{2,}", s)) and not DATE_REGEX.search(s))
            )
            if adj:
                used_ids.add(adj["id"])
                val = adj["text"].strip()
                result["name_en"] = {
                    "layer_id": adj["id"],
                    "extra_layer_ids": _find_duplicate_layer_ids(adj["id"], val, visible_layers, used_ids),
                    "prefix": "",
                    "current": val,
                    "confidence": "high",
                }
                break

    if not result["name_en"]:
        for layer in visible_layers:
            if layer["id"] in used_ids:
                continue
            if _looks_like_english_person_name(layer["text"]):
                used_ids.add(layer["id"])
                val = layer["text"].strip()
                result["name_en"] = {
                    "layer_id": layer["id"],
                    "extra_layer_ids": _find_duplicate_layer_ids(layer["id"], val, visible_layers, used_ids),
                    "prefix": "",
                    "current": val,
                    "confidence": "medium",
                }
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

    for layer in visible_layers:
        if layer["id"] in used_ids:
            continue
        t = layer["text"]
        m = dob_inline_re.match(t)
        if m:
            used_ids.add(layer["id"])
            result["dob"] = {
                "layer_id": layer["id"],
                "extra_layer_ids": [],
                "prefix": m.group(1),
                "current": m.group(2).strip(),
                "confidence": "high",
            }
            break
        if dob_label_re.match(t):
            has_date_or_digit = lambda s: bool(DATE_REGEX.search(s) or re.search(r"\d{2,4}", s))
            adj = (
                _find_adjacent_layer(layer, visible_layers, "right", coord_space, used_ids, has_date_or_digit)
                or _find_adjacent_layer(layer, visible_layers, "below", coord_space, used_ids, has_date_or_digit)
                or _find_adjacent_layer(layer, visible_layers, "left", coord_space, used_ids, has_date_or_digit)
            )
            if adj:
                used_ids.add(adj["id"])
                result["dob"] = {
                    "layer_id": adj["id"],
                    "extra_layer_ids": [],
                    "prefix": "",
                    "current": adj["text"].strip(),
                    "confidence": "high",
                }
                break

    if not result["dob"]:
        date_cands = []
        for layer in visible_layers:
            if layer["id"] in used_ids:
                continue
            m = DATE_REGEX.search(layer["text"])
            if not m:
                continue
            near_ie = _is_near_issue_expiry_label(layer, visible_layers, coord_space)
            year = _extract_year_from_date(layer["text"])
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
            used_ids.add(best_layer["id"])
            result["dob"] = {
                "layer_id": best_layer["id"],
                "extra_layer_ids": [],
                "prefix": prefix,
                "current": full_t[match.start() :].strip(),
                "confidence": "medium",
            }

    # --- 3. Arabic Name ---
    ar_inline_re = re.compile(r"^(\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]\s*)(.+)$")
    ar_label_re = re.compile(r"^\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]?\s*$")
    has_ar = lambda s: bool(re.search(r"[\u0600-\u06FF]", s))

    for layer in visible_layers:
        if layer["id"] in used_ids:
            continue
        t = layer["text"]
        if "الأب" in t or "الأم" in t:
            continue
        m = ar_inline_re.match(t)
        if m and has_ar(m.group(2)):
            used_ids.add(layer["id"])
            val = m.group(2).strip()
            result["name_ar"] = {
                "layer_id": layer["id"],
                "extra_layer_ids": _find_duplicate_layer_ids(layer["id"], val, visible_layers, used_ids),
                "prefix": m.group(1),
                "current": val,
                "confidence": "high",
            }
            break
        if ar_label_re.match(t):
            adj = (
                _find_adjacent_layer(layer, visible_layers, "left", coord_space, used_ids, has_ar)
                or _find_adjacent_layer(layer, visible_layers, "below", coord_space, used_ids, has_ar)
                or _find_adjacent_layer(layer, visible_layers, "any", coord_space, used_ids, has_ar)
            )
            if adj:
                used_ids.add(adj["id"])
                val = adj["text"].strip()
                result["name_ar"] = {
                    "layer_id": adj["id"],
                    "extra_layer_ids": _find_duplicate_layer_ids(adj["id"], val, visible_layers, used_ids),
                    "prefix": "",
                    "current": val,
                    "confidence": "high",
                }
                break

    if not result["name_ar"]:
        for layer in visible_layers:
            if layer["id"] in used_ids:
                continue
            if _looks_like_arabic_person_name(layer["text"]) and not ar_label_re.match(layer["text"]):
                used_ids.add(layer["id"])
                val = layer["text"].strip()
                result["name_ar"] = {
                    "layer_id": layer["id"],
                    "extra_layer_ids": _find_duplicate_layer_ids(layer["id"], val, visible_layers, used_ids),
                    "prefix": "",
                    "current": val,
                    "confidence": "medium",
                }
                break

    return result



def detect_main_photo(preset_json, photos: list[dict], files: dict[str, bytes], canvas_meta: dict | None = None) -> dict | None:
    """Auto-detect the primary portrait/subject photo layer (excluding background and preview thumbnails)."""
    if not photos:
        return None

    bg_entry = _match_zip_entry((canvas_meta or {}).get("bg_image") or "", files)

    if _is_pixellab_plab(preset_json):
        bundle = preset_json["objectsBundle"]
        order = preset_json.get("objectsIds") if isinstance(preset_json.get("objectsIds"), list) else list(bundle.keys())
        order_pos = {k: idx for idx, k in enumerate(order)}
        photo_by_entry = {p["entry_name"]: p for p in photos}

        cands = []
        for key, obj in bundle.items():
            if not isinstance(obj, dict) or bool(obj.get("objectHidden", False)):
                continue
            src = obj.get("shapeImageSrc")
            if not isinstance(src, dict) or not src.get("imgSrcPath"):
                continue
            entry = _match_zip_entry(src["imgSrcPath"], files)
            if not entry or entry == bg_entry or entry not in photo_by_entry:
                continue

            sw = float(_read_num(obj, ("shapeWidth",)) or 0.0)
            sh = float(_read_num(obj, ("shapeHeight",)) or 0.0)
            cw_obj = float(_read_num(obj, ("shapeOldContainerWidth",)) or 0.0)
            ch_obj = float(_read_num(obj, ("shapeOldContainerHeight",)) or 0.0)
            if cw_obj > 0 and ch_obj > 0 and (sw * sh) >= (cw_obj * ch_obj * 0.60):
                continue
            op = _normalize_opacity(_read_num(obj, ("shapeOpacity",)))
            pinfo = photo_by_entry[entry]
            px_area = (pinfo.get("width") or 0) * (pinfo.get("height") or 0)
            box_area = sw * sh
            aspect = (sw / sh) if (sw > 0 and sh > 0) else ((pinfo["width"] / pinfo["height"]) if pinfo.get("height") else 1.0)

            score = 0.0
            # Strongly prefer portrait / square subject boxes over wide banners/signatures
            if 0.55 <= aspect <= 1.15:
                score += 120.0
            elif 0.45 <= aspect <= 1.35:
                score += 60.0
            # Prefer full opacity (watermarks/logos often have <95% opacity)
            if op >= 0.95:
                score += 50.0
            # Larger rendered box area and higher source pixel resolution
            score += min(100.0, box_area / 400.0)
            score += min(80.0, px_area / 20000.0)
            # Foreground z-order tie-breaker
            score += order_pos.get(key, 0) * 0.5

            cands.append((score, {
                "entry_name": entry,
                "obj_key": key,
                "index": pinfo["index"],
                "box_w": sw,
                "box_h": sh,
                "orig_w": pinfo.get("width", 0),
                "orig_h": pinfo.get("height", 0),
            }))

        if cands:
            cands.sort(key=lambda pair: pair[0], reverse=True)
            return cands[0][1]

    # Generic fallback: pick first non-background non-preview photo
    non_bg = [p for p in photos if p["entry_name"] != bg_entry and not p.get("is_preview")]
    chosen = non_bg[0] if non_bg else photos[0]
    return {
        "entry_name": chosen["entry_name"],
        "obj_key": None,
        "index": chosen["index"],
        "box_w": float(chosen.get("width") or 0),
        "box_h": float(chosen.get("height") or 0),
        "orig_w": chosen.get("width", 0),
        "orig_h": chosen.get("height", 0),
    }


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
        if re.search(r"\.(ttf|otf|woff2?|plp|plab|json|txt)$", entry_name, re.I):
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
        "auto_detected": {
            **detect_core_fields(layers, canvas_meta),
            "main_photo": detect_main_photo(preset_json, effective_photos, files, canvas_meta),
        },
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


def _sync_plab_text_intervals(parent_obj: dict, new_text: str):
    """Keep PixelLab interval ranges (font, color, bold, italic, underline) synced to new text length."""
    if not isinstance(parent_obj, dict):
        return
    new_len = len(new_text)
    for field in ("textTextFont", "textTextColor", "textBold", "textItalic", "textUnder"):
        block = parent_obj.get(field)
        if isinstance(block, dict) and len(block) == 1:
            iv = next(iter(block.values()))
            if isinstance(iv, dict) and "textsIntervalsEnd" in iv:
                iv["textsIntervalsStart"] = 0
                iv["textsIntervalsEnd"] = new_len


def _find_shape_box_for_entry(preset_json, entry_name: str, files: dict[str, bytes]) -> tuple[dict | None, float, float]:
    """Return (shape_obj, box_w, box_h) for an embedded image entry in data.plab."""
    if not _is_pixellab_plab(preset_json):
        return (None, 0.0, 0.0)
    bundle = preset_json.get("objectsBundle") or {}
    for obj in bundle.values():
        if not isinstance(obj, dict):
            continue
        src = obj.get("shapeImageSrc")
        if isinstance(src, dict) and src.get("imgSrcPath"):
            matched = _match_zip_entry(src["imgSrcPath"], files)
            if matched == entry_name:
                sw = float(_read_num(obj, ("shapeWidth",)) or 0.0)
                sh = float(_read_num(obj, ("shapeHeight",)) or 0.0)
                return (obj, sw, sh)
    return (None, 0.0, 0.0)


def _convert_replacement_image(
    img_bytes: bytes,
    target_entry: str,
    orig_bytes: bytes,
    box_w: float = 0.0,
    box_h: float = 0.0,
) -> bytes:
    """Cover-fill (aspect-crop) replacement photo cleanly into exact 4-corner box at high resolution."""
    target_info = detect_image_mime(orig_bytes, target_entry)
    try:
        im = Image.open(io.BytesIO(img_bytes))
        im = ImageOps.exif_transpose(im)
        orig_w, orig_h = 0, 0
        try:
            with Image.open(io.BytesIO(orig_bytes)) as oim:
                orig_w, orig_h = oim.size
        except Exception:
            pass

        # Determine exact target aspect ratio from shape box (or original image)
        if box_w > 0 and box_h > 0:
            target_aspect = box_w / box_h
        elif orig_w > 0 and orig_h > 0:
            target_aspect = orig_w / orig_h
        else:
            target_aspect = im.width / max(1, im.height)

        # Keep high resolution (at least original size or 1200px long edge, capped at 2400px)
        base_long = max(orig_w, orig_h, min(max(im.width, im.height), 1800), 1200)
        base_long = min(base_long, 2400)
        if target_aspect >= 1.0:
            tw = int(round(base_long))
            th = max(16, int(round(base_long / target_aspect)))
        else:
            th = int(round(base_long))
            tw = max(16, int(round(base_long * target_aspect)))

        # Cover-fill (crops sides or top/bottom cleanly so all 4 corners are 100% filled with zero stretching)
        # centering=(0.5, 0.28) keeps faces/heads framed cleanly on portraits
        fitted = ImageOps.fit(
            im.convert("RGBA"),
            (tw, th),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.28),
        )

        out = io.BytesIO()
        ext = target_info[0] if target_info else "png"
        if ext == "png":
            fitted.save(out, format="PNG", compress_level=1)
        elif ext == "jpg":
            fitted.convert("RGB").save(out, format="JPEG", quality=96, subsampling=0)
        elif ext == "webp":
            fitted.convert("RGB").save(out, format="WEBP", quality=96)
        else:
            fitted.save(out, format="PNG", compress_level=1)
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
        if layer.get("is_plab"):
            parent = _get_by_path(preset_json, layer["parent_path"])
            _sync_plab_text_intervals(parent, new_text)

    has_res_dir = any(k.startswith("/res/") or k.startswith("res/") for k in files.keys())
    has_fonts_dir = any(k.startswith("fonts/") for k in files.keys())
    for layer_id, (file_name, font_bytes) in font_replacements.items():
        layer = session["layers"][int(layer_id)]
        parent = _get_by_path(preset_json, layer["parent_path"])
        if layer.get("is_plab") and isinstance(parent, dict):
            arc_path = f"/res/{file_name}" if has_res_dir else file_name
            files[arc_path] = font_bytes
            compress_map[arc_path] = zipfile.ZIP_DEFLATED
            ttf = parent.get("textTextFont")
            if isinstance(ttf, dict) and ttf:
                for iv in ttf.values():
                    if isinstance(iv, dict):
                        iv["textsIntervalsFont"] = arc_path
            else:
                txt_len = len(parent.get("textTextString", ""))
                parent["textTextFont"] = {
                    "interval1": {
                        "textsIntervalsFont": arc_path,
                        "textsIntervalsStart": 0,
                        "textsIntervalsEnd": txt_len,
                    }
                }
        else:
            arc_path = f"fonts/{file_name}" if has_fonts_dir else file_name
            files[arc_path] = font_bytes
            compress_map[arc_path] = zipfile.ZIP_DEFLATED
            if isinstance(parent, dict):
                parent[layer["font_key"] or "font"] = arc_path

    for entry_name, img_bytes in photo_replacements.items():
        if entry_name in files:
            shape_obj, box_w, box_h = _find_shape_box_for_entry(preset_json, entry_name, files)
            files[entry_name] = _convert_replacement_image(
                img_bytes, entry_name, files[entry_name], box_w=box_w, box_h=box_h
            )
            if isinstance(shape_obj, dict):
                # Reset old crop & color-removal so the newly cover-fitted photo fills all 4 corners cleanly
                crop = shape_obj.get("shapeImageCropInfo")
                if isinstance(crop, dict):
                    crop["cropInfoPorLeft"] = 0
                    crop["cropInfoPorTop"] = 0
                    crop["cropInfoPorRight"] = 100000
                    crop["cropInfoPorBottom"] = 100000
                    crop["cropInfRot"] = 0
                if "shapeRemoveColorEnabled" in shape_obj:
                    shape_obj["shapeRemoveColorEnabled"] = False

    files[preset_name] = json.dumps(preset_json, ensure_ascii=False).encode("utf-8")

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in files.items():
            # Keep JSON deflated, store binary assets directly for fast CPU repacking
            ctype = zipfile.ZIP_DEFLATED if name == preset_name else zipfile.ZIP_STORED
            zf.writestr(name, data, compress_type=ctype)
    return out.getvalue()


def _find_embedded_font_bytes(font_val: str | None, files: dict[str, bytes]) -> bytes | None:
    if not font_val:
        return None
    entry = _match_zip_entry(font_val, files)
    if entry and entry in files:
        return files[entry]
    return None


_AR_RESHAPER = arabic_reshaper.ArabicReshaper({"delete_harakat": False, "support_ligatures": True})


def _font_renders_text(font, sample_text: str) -> bool:
    if not sample_text:
        return True
    sample = "".join(ch for ch in sample_text if not ch.isspace())[:5]
    if not sample:
        return True
    try:
        notdef_mask = bytes(font.getmask("\uffff"))
        for ch in sample:
            bb = font.getbbox(ch)
            if not bb or (bb[2] - bb[0]) <= 0 or (bb[3] - bb[1]) <= 0:
                return False
            ch_mask = bytes(font.getmask(ch))
            if not ch_mask or (notdef_mask and ch_mask == notdef_mask):
                return False
        return True
    except Exception:
        return True


def _find_plp_script_font(files: dict[str, bytes] | None, size: int, sample_text: str):
    if not files or not sample_text:
        return None
    for data in files.values():
        if len(data) < 20000:
            continue
        if data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            continue
        try:
            cand = ImageFont.truetype(io.BytesIO(data), size=size)
            if _font_renders_text(cand, sample_text):
                return cand
        except Exception:
            continue
    return None


def _load_pil_font(
    is_arabic: bool,
    is_bengali: bool,
    size: int,
    custom_bytes: bytes | None = None,
    bold: bool = False,
    sample_text: str = "",
    files: dict[str, bytes] | None = None,
    font_hint: str = "",
):
    size = max(12, int(round(size or 36)))
    if custom_bytes:
        try:
            cand = ImageFont.truetype(io.BytesIO(custom_bytes), size=size)
            if _font_renders_text(cand, sample_text):
                return cand
        except Exception:
            pass

    # Only use the exact font assigned to this layer (never steal an unrelated layer's font from /res/)
    # If the layer's own embedded font lacks glyphs for this script, fall back cleanly to the matched script font below.

    hint_low = (font_hint or "").lower()
    want_bold = bold or any(k in hint_low for k in ("bold", "black", "heavy", "semibold", "medium", "extrabold"))
    want_serif = any(k in hint_low for k in ("amiri", "serif", "naskh", "times", "georgia"))

    if is_arabic:
        if want_serif:
            font_ids = ("amiri_bold", "almarai_bold", "tajawal_bold") if want_bold else ("amiri_regular", "almarai_regular", "tajawal_regular")
        elif want_bold:
            font_ids = ("almarai_bold", "tajawal_bold", "amiri_bold")
        else:
            font_ids = ("almarai_regular", "tajawal_regular", "amiri_regular", "almarai_bold")
        if custom_bytes is not None:
            size = max(12, int(round(size * 0.82)))
    elif is_bengali:
        font_ids = ("hind_siliguri_bold", "hind_siliguri_regular") if want_bold else ("hind_siliguri_regular", "hind_siliguri_bold")
    else:
        if want_bold:
            font_ids = ("lato_bold", "poppins_bold")
        else:
            font_ids = ("lato_regular", "poppins_regular", "lato_bold")
        if custom_bytes is None and font_hint:
            size = max(12, int(round(size * 0.90)))

    for fid in font_ids:
        fmeta = get_font_by_id(fid)
        if fmeta:
            try:
                cand = ImageFont.truetype(io.BytesIO(fetch_font_bytes(fmeta)), size=size)
                if _font_renders_text(cand, sample_text):
                    return cand
            except Exception:
                continue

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


def _apply_plab_crop(im: Image.Image, crop_info: dict | None) -> Image.Image:
    if not isinstance(crop_info, dict):
        return im
    w, h = im.size
    left = int(round((float(crop_info.get("cropInfoPorLeft", 0)) / 100000.0) * w))
    top = int(round((float(crop_info.get("cropInfoPorTop", 0)) / 100000.0) * h))
    right = int(round((float(crop_info.get("cropInfoPorRight", 100000)) / 100000.0) * w))
    bottom = int(round((float(crop_info.get("cropInfoPorBottom", 100000)) / 100000.0) * h))
    left = max(0, min(w - 1, left))
    top = max(0, min(h - 1, top))
    right = max(left + 1, min(w, right))
    bottom = max(top + 1, min(h, bottom))
    if (left, top, right, bottom) != (0, 0, w, h):
        im = im.crop((left, top, right, bottom))

    rot = float(crop_info.get("cropInfRot", 0) or 0)
    if abs(rot) > 0.1:
        im = im.rotate(-rot, resample=Image.Resampling.BICUBIC, expand=True)

    if crop_info.get("mHbGHc"):
        im = ImageOps.mirror(im)
    if crop_info.get("n7gV4v"):
        im = ImageOps.flip(im)

    if crop_info.get("cropInfCirc"):
        cw, ch = im.size
        mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(mask).ellipse([(0, 0), (cw, ch)], fill=255)
        im = im.convert("RGBA")
        # Intersect with existing alpha instead of discarding transparency
        orig_a = im.getchannel("A")
        try:
            import numpy as np
            comb = np.minimum(np.array(orig_a), np.array(mask))
            im.putalpha(Image.fromarray(comb, mode="L"))
        except Exception:
            im.putalpha(mask)
    return im


def _apply_remove_color(im: Image.Image, target_color_val, tolerance: float) -> Image.Image:
    """Fast Pillow color-key removal matching PixelLab's shapeRemoveColorEnabled."""
    tr, tg, tb, _ = _android_int_to_rgba(target_color_val, default=(255, 255, 255, 255))
    tol = max(4.0, min(55.0, float(tolerance or 10) * 0.42))
    im = im.convert("RGBA")
    try:
        import numpy as np
        arr = np.array(im, dtype=np.float32)
        dist = np.sqrt((arr[:, :, 0] - tr) ** 2 + (arr[:, :, 1] - tg) ** 2 + (arr[:, :, 2] - tb) ** 2)
        mask = dist <= tol
        arr[mask, 3] = 0
        return Image.fromarray(arr.astype(np.uint8), mode="RGBA")
    except Exception:
        return im


def _fit_dim_preserving_aspect(w: float, h: float, max_dim: int = MAX_RENDER_DIM) -> tuple[int, int]:
    """Scale (w, h) proportionally so neither side exceeds max_dim (NEVER distort aspect ratio!)."""
    w = max(1.0, float(w))
    h = max(1.0, float(h))
    long_side = max(w, h)
    if long_side > max_dim:
        s = max_dim / long_side
        w *= s
        h *= s
    return (max(100, int(round(w))), max(100, int(round(h))))


def _render_plab_gradient(cw: int, ch: int, grad_str: str | None, fallback_rgba: tuple[int, int, int, int]) -> Image.Image:
    """Render PixelLab bgGradientV2 (e.g. 'v2;3;0/50/100/50;-6381922/-14575885;0.0/1.0') cleanly."""
    if not grad_str or not isinstance(grad_str, str):
        return Image.new("RGBA", (cw, ch), fallback_rgba)
    try:
        parts = grad_str.split(";")
        if len(parts) < 5:
            return Image.new("RGBA", (cw, ch), fallback_rgba)
        coords = [float(x) for x in parts[2].split("/")]
        colors = [_android_int_to_rgba(int(c)) for c in parts[3].split("/")]
        stops = [float(p) for p in parts[4].split("/")]
        if len(coords) < 4 or len(colors) < 2 or len(stops) != len(colors):
            return Image.new("RGBA", (cw, ch), fallback_rgba)
        import numpy as np
        # Compute at a fast intermediate resolution then upscale smoothly
        gw, gh = min(cw, 512), min(ch, 512)
        xs = np.linspace(0.0, 100.0, gw, dtype=np.float32)[None, :]
        ys = np.linspace(0.0, 100.0, gh, dtype=np.float32)[:, None]
        x1, y1, x2, y2 = coords[0], coords[1], coords[2], coords[3]
        dx, dy = (x2 - x1), (y2 - y1)
        denom = dx * dx + dy * dy
        if denom < 1e-6:
            t = np.zeros((gh, gw), dtype=np.float32)
        else:
            t = np.clip(((xs - x1) * dx + (ys - y1) * dy) / denom, 0.0, 1.0)
        stops_arr = np.array(stops, dtype=np.float32)
        out = np.zeros((gh, gw, 4), dtype=np.uint8)
        for ch_i in range(4):
            cvals = np.array([c[ch_i] for c in colors], dtype=np.float32)
            out[:, :, ch_i] = np.clip(np.interp(t, stops_arr, cvals), 0, 255).astype(np.uint8)
        return Image.fromarray(out, mode="RGBA").resize((cw, ch), resample=Image.Resampling.BILINEAR)
    except Exception:
        return Image.new("RGBA", (cw, ch), fallback_rgba)


def _safe_alpha_composite(canvas: Image.Image, overlay: Image.Image, x: int, y: int) -> None:
    """Alpha-composite overlay onto canvas safely even when x/y are negative or extend past edges."""
    cw, ch = canvas.size
    ow, oh = overlay.size
    src_x0 = max(0, -x)
    src_y0 = max(0, -y)
    dst_x0 = max(0, x)
    dst_y0 = max(0, y)
    copy_w = min(ow - src_x0, cw - dst_x0)
    copy_h = min(oh - src_y0, ch - dst_y0)
    if copy_w <= 0 or copy_h <= 0:
        return
    if src_x0 == 0 and src_y0 == 0 and copy_w == ow and copy_h == oh:
        canvas.alpha_composite(overlay, (dst_x0, dst_y0))
    else:
        cropped = overlay.crop((src_x0, src_y0, src_x0 + copy_w, src_y0 + copy_h))
        canvas.alpha_composite(cropped, (dst_x0, dst_y0))


def _select_background_canvas(parsed: dict) -> tuple[Image.Image, str | None, float, float]:
    files = parsed["files"]
    canvas_meta = parsed.get("canvas_meta") or {}
    is_plab = bool(canvas_meta.get("is_plab"))
    bg_type = canvas_meta.get("bg_type")
    bg_entry = _match_zip_entry(canvas_meta.get("bg_image") or "", files)
    meta_w = float(canvas_meta.get("width") or 0)
    meta_h = float(canvas_meta.get("height") or 0)

    canvas = None
    chosen_entry = None

    # For native PixelLab data.plab, respect bgType strictly:
    # bgType 0/1 = Solid color (bgColor); 2 = Gradient (bgGradientV2); 3 = Transparent; 4 = Gallery photo
    use_bg_photo = bool(bg_entry and detect_image_mime(files[bg_entry], bg_entry))
    if is_plab and bg_type is not None and bg_type in (0, 1, 2, 3):
        use_bg_photo = False

    if use_bg_photo:
        try:
            canvas = Image.open(io.BytesIO(files[bg_entry])).convert("RGBA")
            canvas = _apply_plab_crop(canvas, canvas_meta.get("bg_crop"))
            bg_rot = float(canvas_meta.get("bg_rotation") or 0.0)
            if abs(bg_rot) > 0.1:
                canvas = canvas.rotate(-bg_rot, resample=Image.Resampling.BICUBIC, expand=True)
            # If canvas has explicit bgWidth x bgHeight with a different aspect ratio, fit cleanly
            if meta_w >= 100 and meta_h >= 100:
                img_aspect = canvas.width / max(1.0, float(canvas.height))
                meta_aspect = meta_w / max(1.0, meta_h)
                if (not canvas_meta.get("bg_photo_forced_dim", True)) or abs(img_aspect - meta_aspect) / max(0.01, meta_aspect) > 0.04:
                    target_w, target_h = _fit_dim_preserving_aspect(meta_w, meta_h, MAX_RENDER_DIM)
                    canvas = ImageOps.fit(canvas, (target_w, target_h), method=Image.Resampling.LANCZOS)
            chosen_entry = bg_entry
        except Exception:
            canvas = None

    # Native data.plab with solid/gradient/transparent background: build exact aspect-preserving canvas
    # (NEVER hijack a foreground shape* image as the background canvas!)
    if canvas is None and is_plab and meta_w >= 50 and meta_h >= 50:
        cw, ch = _fit_dim_preserving_aspect(meta_w, meta_h, MAX_RENDER_DIM)
        if bg_type == 3:
            canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        elif bg_type == 2:
            bg_rgba = _android_int_to_rgba(canvas_meta.get("bg_color"), default=(255, 255, 255, 255))
            canvas = _render_plab_gradient(cw, ch, canvas_meta.get("bg_gradient"), bg_rgba)
        else:
            bg_rgba = _android_int_to_rgba(canvas_meta.get("bg_color"), default=(255, 255, 255, 255))
            canvas = Image.new("RGBA", (cw, ch), bg_rgba)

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

    if canvas is None and meta_w >= 50 and meta_h >= 50:
        cw, ch = _fit_dim_preserving_aspect(meta_w, meta_h, MAX_RENDER_DIM)
        bg_rgba = _android_int_to_rgba(canvas_meta.get("bg_color"), default=(255, 255, 255, 255))
        canvas = Image.new("RGBA", (cw, ch), bg_rgba)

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

    ref_w = float(meta_w or canvas.width)
    ref_h = float(meta_h or canvas.height)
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
        if HAS_RAQM:
            return line
        try:
            return get_display(_AR_RESHAPER.reshape(line))
        except Exception:
            return line
    return line


def _apply_shape_color_overlay(im: Image.Image, overlay_color_val) -> Image.Image:
    """Apply PixelLab shapeColorOverlayEnabled preserving original alpha transparency."""
    r, g, b, oa = _android_int_to_rgba(overlay_color_val, default=(0, 0, 0, 255))
    im = im.convert("RGBA")
    orig_a = im.getchannel("A")
    solid = Image.new("RGBA", im.size, (r, g, b, 255))
    solid.putalpha(orig_a)
    if oa < 255:
        alpha_factor = oa / 255.0
        return Image.blend(im, solid, alpha_factor)
    return solid


def _apply_shape_stroke(im: Image.Image, stroke_px: int, stroke_rgba: tuple[int, int, int, int]) -> tuple[Image.Image, int]:
    """Add crisp alpha-contour stroke around a shape/image layer."""
    if stroke_px <= 0:
        return im, 0
    pad = stroke_px + 2
    nw, nh = im.width + pad * 2, im.height + pad * 2
    padded = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
    padded.paste(im, (pad, pad))
    alpha = padded.getchannel("A")
    # Dilate alpha mask cleanly using MaxFilter
    ksize = max(3, (stroke_px * 2) | 1)
    dilated = alpha.filter(ImageFilter.MaxFilter(size=min(ksize, 31)))
    stroke_layer = Image.new("RGBA", (nw, nh), (stroke_rgba[0], stroke_rgba[1], stroke_rgba[2], 255))
    if stroke_rgba[3] < 255:
        scale_a = stroke_rgba[3] / 255.0
        dilated = dilated.point(lambda p: int(round(p * scale_a)))
    stroke_layer.putalpha(dilated)
    stroke_layer.alpha_composite(padded, (0, 0))
    return stroke_layer, pad


def _apply_shape_shadow(
    im: Image.Image,
    radius: float,
    dx: float,
    dy: float,
    shadow_rgba: tuple[int, int, int, int],
) -> tuple[Image.Image, int, int]:
    """Add Gaussian drop shadow behind a shape/image layer."""
    blur_r = max(1.0, float(radius))
    pad_x = int(math.ceil(blur_r * 2.5 + abs(dx))) + 4
    pad_y = int(math.ceil(blur_r * 2.5 + abs(dy))) + 4
    nw, nh = im.width + pad_x * 2, im.height + pad_y * 2
    out = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))

    sh_mask = Image.new("L", (nw, nh), 0)
    sh_mask.paste(im.getchannel("A"), (int(round(pad_x + dx)), int(round(pad_y + dy))))
    sh_mask = sh_mask.filter(ImageFilter.GaussianBlur(radius=blur_r))
    if shadow_rgba[3] < 255:
        scale_a = shadow_rgba[3] / 255.0
        sh_mask = sh_mask.point(lambda p: int(round(p * scale_a)))

    sh_layer = Image.new("RGBA", (nw, nh), (shadow_rgba[0], shadow_rgba[1], shadow_rgba[2], 255))
    sh_layer.putalpha(sh_mask)
    out.alpha_composite(sh_layer, (0, 0))
    out.alpha_composite(im, (pad_x, pad_y))
    return out, pad_x, pad_y


def _draw_plab_shape(canvas: Image.Image, obj: dict, files: dict[str, bytes], fallback_cw: float = 0.0, fallback_ch: float = 0.0):
    """Render a native PixelLab shape/image layer with crop, flip, remove-color, color-overlay, stroke, shadow, opacity, and rotation."""
    if bool(obj.get("objectHidden", False)):
        return
    src = obj.get("shapeImageSrc")
    if not isinstance(src, dict) or not src.get("imgSrcPath"):
        return
    entry = _match_zip_entry(src["imgSrcPath"], files)
    if not entry or not detect_image_mime(files[entry], entry):
        return

    try:
        fg = Image.open(io.BytesIO(files[entry])).convert("RGBA")
    except Exception:
        return

    fg = _apply_plab_crop(fg, obj.get("shapeImageCropInfo"))

    if bool(obj.get("shapeRemoveColorEnabled", False)):
        ct = obj.get("shapeRemoveColorCT")
        if isinstance(ct, list) and len(ct) >= 2:
            fg = _apply_remove_color(fg, ct[0], float(ct[1]))
        rm_blur = float(_read_num(obj, ("shapeRemoveColorBlur",)) or 0.0)
        if rm_blur > 0.2:
            a_ch = fg.getchannel("A").filter(ImageFilter.GaussianBlur(radius=min(6.0, rm_blur * 0.5)))
            fg.putalpha(a_ch)

    if bool(obj.get("shapeColorOverlayEnabled", False)):
        fg = _apply_shape_color_overlay(fg, obj.get("shapeColorOverlayColor"))

    raw_cw = _read_num(obj, ("shapeOldContainerWidth",))
    raw_ch = _read_num(obj, ("shapeOldContainerHeight",))
    cw = float(raw_cw if (raw_cw and raw_cw > 0) else (fallback_cw if fallback_cw > 0 else canvas.width))
    ch = float(raw_ch if (raw_ch and raw_ch > 0) else (fallback_ch if fallback_ch > 0 else canvas.height))
    sx = canvas.width / max(1.0, cw)
    sy = canvas.height / max(1.0, ch)
    avg_s = (sx + sy) * 0.5

    sw = _read_num(obj, ("shapeWidth",))
    sh = _read_num(obj, ("shapeHeight",))
    if sw and sh:
        tw = max(2, int(round(sw * sx)))
        th = max(2, int(round(sh * sy)))
        fg = fg.resize((tw, th), resample=Image.Resampling.LANCZOS)

    pad_x_total = 0
    pad_y_total = 0

    if bool(obj.get("shapeStrokeEnabled", False)):
        st_w = float(_read_num(obj, ("shapeStrokeWidth",)) or 2.0)
        st_px = max(1, int(round(st_w * avg_s * 0.5)))
        st_col = _android_int_to_rgba(obj.get("shapeStrokeColor"), default=(255, 255, 255, 255))
        fg, st_pad = _apply_shape_stroke(fg, st_px, st_col)
        pad_x_total += st_pad
        pad_y_total += st_pad

    op = _normalize_opacity(_read_num(obj, ("shapeOpacity",)))
    include_shadow_op = bool(obj.get("shapeOpacityShadowInclude", False))

    if op < 0.99 and not include_shadow_op:
        alpha = fg.getchannel("A").point(lambda p: int(round(p * op)))
        fg.putalpha(alpha)

    if bool(obj.get("shapeShadowEnabled", False)):
        sh_r = float(_read_num(obj, ("shapeShadowRadius",)) or 6.0) * avg_s * 0.35
        sh_dx = float(_read_num(obj, ("shapeShadowDx",)) or 0.0) * sx
        sh_dy = float(_read_num(obj, ("shapeShadowDy",)) or 0.0) * sy
        sh_col = _android_int_to_rgba(obj.get("shapeShadowColor"), default=(0, 0, 0, 180))
        fg, sx_pad, sy_pad = _apply_shape_shadow(fg, sh_r, sh_dx, sh_dy, sh_col)
        pad_x_total += sx_pad
        pad_y_total += sy_pad

    if op < 0.99 and include_shadow_op:
        alpha = fg.getchannel("A").point(lambda p: int(round(p * op)))
        fg.putalpha(alpha)

    rot = float(_read_num(obj, ("shapeRotation",)) or 0.0)
    if abs(rot) > 0.1:
        ow_pre, oh_pre = fg.size
        fg = fg.rotate(-rot, resample=Image.Resampling.BICUBIC, expand=True)
        pad_x_total += int(round((fg.width - ow_pre) * 0.5))
        pad_y_total += int(round((fg.height - oh_pre) * 0.5))

    x = float(_read_num(obj, ("shapeX",)) or 0.0) * sx - pad_x_total
    y = float(_read_num(obj, ("shapeY",)) or 0.0) * sy - pad_y_total
    _safe_alpha_composite(canvas, fg, int(round(x)), int(round(y)))

def _draw_text_layer(
    canvas: Image.Image,
    layer: dict,
    orig_layer: dict | None,
    files: dict[str, bytes],
    font_replacements: dict[int, tuple[str, bytes]],
    default_ref_w: float,
    default_ref_h: float,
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
    is_plab = bool(layer.get("is_plab"))

    custom_font_bytes = None
    if layer["id"] in font_replacements:
        custom_font_bytes = font_replacements[layer["id"]][1]
    else:
        custom_font_bytes = _find_embedded_font_bytes(layer.get("font_val"), files)

    out_w, out_h = canvas.size
    ref_w = float(layer.get("container_w") or default_ref_w)
    ref_h = float(layer.get("container_h") or default_ref_h)
    eff_mode = "px" if is_plab else coord_mode

    scale_x_canvas = out_w / max(1.0, ref_w)
    scale_y_canvas = out_h / max(1.0, ref_h)
    avg_canvas_scale = (scale_x_canvas + scale_y_canvas) * 0.5

    raw_size = float(layer.get("size") or 36.0)
    layer_scale = max(0.25, float(layer.get("scale_y", 1.0) or 1.0))
    font_px = max(12, int(round(raw_size * layer_scale * scale_y_canvas)))

    lines = txt.splitlines() or [txt]
    shaped_lines = [_shape_text_line(ln, is_ar) for ln in lines]
    sample_for_font = shaped_lines[0] if shaped_lines else txt

    font_hint = layer.get("font_val") or ""
    font = _load_pil_font(is_ar, is_bn, font_px, custom_font_bytes, bold=bool(layer.get("bold")), sample_text=sample_for_font, files=files, font_hint=font_hint)

    tmp_draw = ImageDraw.Draw(canvas)

    # Word-wrap when native PixelLab textMaxWidth > 0, and auto-fit if edited text overflows
    explicit_max_w = None
    if layer.get("width") and layer["width"] > 0:
        explicit_max_w = _map_coord(layer["width"], ref_w, out_w, eff_mode) * max(0.5, float(layer.get("scale_x", 1.0) or 1.0))

    if is_plab and explicit_max_w and explicit_max_w > 40:
        wrapped_raw = []
        for raw_ln in lines:
            words = raw_ln.split(" ")
            cur = ""
            for w in words:
                cand = f"{cur} {w}".strip() if cur else w
                if cur and tmp_draw.textlength(_shape_text_line(cand, is_ar), font=font) > explicit_max_w * 1.02:
                    wrapped_raw.append(cur)
                    cur = w
                else:
                    cur = cand
            if cur or not words:
                wrapped_raw.append(cur)
        if wrapped_raw:
            lines = wrapped_raw
            shaped_lines = [_shape_text_line(ln, is_ar) for ln in lines]

    was_edited = bool(orig_layer and orig_layer.get("orig_text") and orig_layer["orig_text"].strip() != layer["text"].strip())
    target_max_w = explicit_max_w if was_edited else None
    if was_edited and not target_max_w:
        orig_lines = orig_layer["orig_text"].splitlines() or [orig_layer["orig_text"]]
        orig_w = max(tmp_draw.textlength(_shape_text_line(ol, is_ar), font=font) for ol in orig_lines)
        if orig_w > 40:
            target_max_w = max(orig_w * 1.30, out_w * 0.25)

    if target_max_w and target_max_w > 40:
        cur_max_w = max(tmp_draw.textlength(sl, font=font) for sl in shaped_lines)
        if cur_max_w > target_max_w:
            ratio = max(0.62, target_max_w / cur_max_w)
            font_px = max(12, int(round(font_px * ratio)))
            font = _load_pil_font(is_ar, is_bn, font_px, custom_font_bytes, bold=bool(layer.get("bold")), sample_text=sample_for_font, files=files, font_hint=font_hint)

    if layer.get("x") is not None:
        x = _map_coord(layer["x"], ref_w, out_w, eff_mode)
    else:
        x = out_w * 0.05

    if layer.get("y") is not None:
        y = _map_coord(layer["y"], ref_h, out_h, eff_mode)
    else:
        y = out_h * 0.05 + layer["id"] * (font_px * 1.45)

    x = max(-float(out_w) * 0.5, min(float(out_w - 2), x))
    y = max(-float(out_h) * 0.5, min(float(out_h - 2), y))

    # In PixelLab data.plab, shapeX/shapeY is ALWAYS the top-left corner of the text box
    align = layer.get("align") or "left"
    anchor_mode = "left" if is_plab else align

    r, g, b, a = _android_int_to_rgba(layer.get("color"))
    a = int(round(a * float(layer.get("opacity", 1.0))))
    fill_rgba = (r, g, b, max(0, min(255, a)))

    stroke_w = 0
    stroke_fill = None
    if layer.get("stroke_enabled") and layer.get("stroke_width", 0) > 0:
        stroke_w = max(1, int(round(layer["stroke_width"] * avg_canvas_scale * 0.5)))
        stroke_fill = _android_int_to_rgba(layer.get("stroke_color"), default=(0, 0, 0, 255))

    line_gap = int(round(font_px * 0.22))
    if layer.get("line_spacing") is not None and layer["line_spacing"] != 0:
        line_gap = int(round(float(layer["line_spacing"]) * scale_y_canvas))

    line_metrics = []
    max_line_w = 0
    total_h = 0
    for sl in shaped_lines:
        bbox = tmp_draw.textbbox((0, 0), sl, font=font, stroke_width=stroke_w)
        lw = max(1, bbox[2] - bbox[0])
        lh = max(int(round(font_px * 0.85)), bbox[3] - bbox[1])
        line_metrics.append((sl, lw, lh, bbox[0], bbox[1]))
        max_line_w = max(max_line_w, lw)
        total_h += lh
    total_h += line_gap * max(0, len(line_metrics) - 1)

    pad = max(24, stroke_w * 3 + int(round((layer.get("shadow_radius") or 0) * avg_canvas_scale * 2)))
    box_w = int(math.ceil(max_line_w)) + pad * 2
    extra_top = max((m[4] for m in line_metrics), default=0) if is_plab else 0
    box_h = int(math.ceil(total_h + max(0, extra_top))) + pad * 2
    layer_img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    ldraw = ImageDraw.Draw(layer_img)

    # Optional text background box
    if layer.get("bg_enabled"):
        bg_col = _android_int_to_rgba(layer.get("bg_color"), default=(0, 0, 0, 160))
        pl = int(round((layer.get("bg_pad_l") or 0) * scale_x_canvas))
        pr = int(round((layer.get("bg_pad_r") or 0) * scale_x_canvas))
        pt = int(round((layer.get("bg_pad_t") or 0) * scale_y_canvas))
        pb = int(round((layer.get("bg_pad_b") or 0) * scale_y_canvas))
        br = int(round((layer.get("bg_radius") or 0) * avg_canvas_scale))
        rect = [max(0, pad - pl), max(0, pad - pt), min(box_w, pad + int(max_line_w) + pr), min(box_h, pad + int(total_h) + pb)]
        if br > 0:
            ldraw.rounded_rectangle(rect, radius=br, fill=bg_col)
        else:
            ldraw.rectangle(rect, fill=bg_col)

    # Optional outer shadow
    if layer.get("shadow_enabled"):
        sh_img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        sh_draw = ImageDraw.Draw(sh_img)
        sh_col = _android_int_to_rgba(layer.get("shadow_color"), default=(0, 0, 0, 160))
        sdx = float(layer.get("shadow_dx") or 0.0) * scale_x_canvas
        sdy = float(layer.get("shadow_dy") or 0.0) * scale_y_canvas
        cy_sh = pad
        for sl, lw, lh, bx0, by0 in line_metrics:
            if align == "center":
                lx_sh = pad + (max_line_w - lw) / 2.0 - bx0 + sdx
            elif align == "right":
                lx_sh = pad + (max_line_w - lw) - bx0 + sdx
            else:
                lx_sh = pad - bx0 + sdx
            y_sh = (cy_sh + sdy) if is_plab else (cy_sh - by0 + sdy)
            sh_draw.text((lx_sh, y_sh), sl, font=font, fill=sh_col)
            cy_sh += lh + line_gap
        blur_r = max(1.0, float(layer.get("shadow_radius") or 3.0) * avg_canvas_scale * 0.5)
        sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=blur_r))
        layer_img = Image.alpha_composite(layer_img, sh_img)
        ldraw = ImageDraw.Draw(layer_img)

    # Crisp main text
    cy = pad
    for sl, lw, lh, bx0, by0 in line_metrics:
        if align == "center":
            lx = pad + (max_line_w - lw) / 2.0 - bx0
        elif align == "right":
            lx = pad + (max_line_w - lw) - bx0
        else:
            lx = pad - bx0
        y_draw = cy if is_plab else (cy - by0)
        ldraw.text(
            (lx, y_draw),
            sl,
            font=font,
            fill=fill_rgba,
            stroke_width=stroke_w,
            stroke_fill=stroke_fill,
        )
        if layer.get("underline"):
            ul_y = int(round(y_draw + lh + max(2, font_px * 0.06)))
            ul_th = max(2, int(round(font_px * 0.06)))
            ldraw.line([(lx + bx0, ul_y), (lx + bx0 + lw, ul_y)], fill=fill_rgba, width=ul_th)
        cy += lh + line_gap

    rotation = float(layer.get("rotation") or 0.0)
    if abs(rotation) > 0.1:
        layer_img = layer_img.rotate(-rotation, resample=Image.Resampling.BICUBIC, expand=True)

    # When editing an Arabic RTL text layer in data.plab, keep its right edge aligned to original right edge if text length changed
    if is_plab and is_ar and orig_layer and orig_layer.get("orig_text") and orig_layer["orig_text"].strip() != layer["text"].strip():
        orig_shaped = _shape_text_line(orig_layer["orig_text"], True)
        orig_w = tmp_draw.textlength(orig_shaped, font=font)
        x = x + (orig_w - max_line_w)

    if anchor_mode == "center":
        paste_x = int(round(x - layer_img.width / 2.0))
    elif anchor_mode == "right":
        paste_x = int(round(x - layer_img.width + pad))
    else:
        paste_x = int(round(x - pad))
    paste_y = int(round(y - pad))

    _safe_alpha_composite(canvas, layer_img, paste_x, paste_y)


def render_plp_to_png_info(
    edited_plp_bytes: bytes,
    session: dict,
    font_replacements: dict[int, tuple[str, bytes]],
    resolution_mode: str = "hd",
) -> tuple[bytes, int, int]:
    """Render edited .plp to crisp high-resolution PNG and return (png_bytes, width, height)."""
    parsed = parse_plp_bytes(edited_plp_bytes)
    files = parsed["files"]
    preset_json = parsed["preset_json"]
    canvas_meta = parsed.get("canvas_meta") or {}

    base_canvas, bg_entry, ref_w, ref_h = _select_background_canvas(parsed)

    target_long = RESOLUTION_TARGETS.get(resolution_mode, 2400)
    cur_long = max(base_canvas.width, base_canvas.height)
    upscale = 1.0
    if target_long > 0 and cur_long < target_long:
        upscale = min(3.5, target_long / float(cur_long))
    out_w, out_h = _fit_dim_preserving_aspect(base_canvas.width * upscale, base_canvas.height * upscale, MAX_RENDER_DIM)

    if (out_w, out_h) != base_canvas.size:
        canvas = base_canvas.resize((out_w, out_h), resample=Image.Resampling.LANCZOS)
        if upscale >= 1.25:
            rgb = canvas.convert("RGB").filter(ImageFilter.UnsharpMask(radius=1.0, percent=70, threshold=3))
            r_ch, g_ch, b_ch = rgb.split()
            _, _, _, a_ch = canvas.split()
            canvas = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
    else:
        canvas = base_canvas

    orig_layers = session.get("layers") or []

    # Native PixelLab data.plab: render ALL shapes & text layers in exact objectsIds z-order!
    if _is_pixellab_plab(preset_json):
        bundle = preset_json["objectsBundle"]
        order = preset_json.get("objectsIds") if isinstance(preset_json.get("objectsIds"), list) else list(bundle.keys())
        layer_by_key = {l["obj_key"]: l for l in parsed["layers"] if l.get("obj_key")}

        # Compute median valid viewport container size across objects so layers with missing/0 container dims never crunch to top-left
        cws = sorted(float(v) for o in bundle.values() if isinstance(o, dict) for v in [_read_num(o, ("shapeOldContainerWidth",))] if v and v > 0)
        chs = sorted(float(v) for o in bundle.values() if isinstance(o, dict) for v in [_read_num(o, ("shapeOldContainerHeight",))] if v and v > 0)
        fallback_cw = cws[len(cws) // 2] if cws else ref_w
        fallback_ch = chs[len(chs) // 2] if chs else ref_h

        rendered_keys = set()
        for key in list(order) + [k for k in bundle.keys() if k not in order]:
            if key in rendered_keys or key not in bundle:
                continue
            rendered_keys.add(key)
            obj = bundle[key]
            if not isinstance(obj, dict):
                continue
            if key in layer_by_key:
                layer = layer_by_key[key]
                orig_layer = orig_layers[layer["id"]] if layer["id"] < len(orig_layers) else None
                _draw_text_layer(
                    canvas=canvas,
                    layer=layer,
                    orig_layer=orig_layer,
                    files=files,
                    font_replacements=font_replacements,
                    default_ref_w=fallback_cw,
                    default_ref_h=fallback_ch,
                    coord_mode="px",
                )
            elif "shapeImageSrc" in obj:
                _draw_plab_shape(canvas, obj, files, fallback_cw=fallback_cw, fallback_ch=fallback_ch)
    else:
        _, _, coord_mode = _estimate_coord_space(parsed["layers"], canvas_meta)
        for layer in parsed["layers"]:
            orig_layer = orig_layers[layer["id"]] if layer["id"] < len(orig_layers) else None
            _draw_text_layer(
                canvas=canvas,
                layer=layer,
                orig_layer=orig_layer,
                files=files,
                font_replacements=font_replacements,
                default_ref_w=ref_w,
                default_ref_h=ref_h,
                coord_mode=coord_mode,
            )

    out = io.BytesIO()
    save_img = canvas
    if canvas.mode == "RGBA":
        alpha_min, _ = canvas.getchannel("A").getextrema()
        if alpha_min == 255:
            save_img = canvas.convert("RGB")
    save_img.save(out, format="PNG", compress_level=1, dpi=(300, 300))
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
