"""Pillow PNG renderer with Arabic RTL reshaping, center-crop photo box, and grid calibrator."""

import io
import os
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont, ImageOps


def load_font(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    if font_path and os.path.exists(font_path):
        return ImageFont.truetype(font_path, size=size)
    # Fallback to common Linux/Android system fonts if custom font not uploaded yet
    fallbacks = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
        "/system/fonts/Roboto-Bold.ttf",
    ]
    for fb in fallbacks:
        if os.path.exists(fb):
            return ImageFont.truetype(fb, size=size)
    return ImageFont.load_default()


def shape_rtl_text(text: str) -> str:
    reshaped = arabic_reshaper.reshape(text)
    return get_display(reshaped)


def create_rounded_mask(width: int, height: int, radius: int) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([(0, 0), (width, height)], radius=radius, fill=255)
    return mask


def render_card_png(
    config: dict,
    name_en: str = "",
    dob: str = "",
    name_ar: str = "",
    user_photo_bytes: bytes | None = None,
) -> bytes:
    template_path = config["template_path"]
    if not os.path.exists(template_path):
        raise FileNotFoundError(
            f"Template image not found at '{template_path}'. "
            "Upload your blank PixelLab PNG there first."
        )

    base = Image.open(template_path).convert("RGBA")

    # 1. Paste user photo (center-cropped to exact box size with optional rounded corners)
    photo_cfg = config.get("photo_box", {})
    if photo_cfg.get("enabled", True) and user_photo_bytes:
        user_img = Image.open(io.BytesIO(user_photo_bytes)).convert("RGBA")
        w = int(photo_cfg["width"])
        h = int(photo_cfg["height"])
        x = int(photo_cfg["x"])
        y = int(photo_cfg["y"])
        radius = int(photo_cfg.get("border_radius", 0))

        fitted = ImageOps.fit(user_img, (w, h), method=Image.Resampling.LANCZOS)
        if radius > 0:
            mask = create_rounded_mask(w, h, radius)
            base.paste(fitted, (x, y), mask)
        else:
            base.paste(fitted, (x, y), fitted)

    # 2. Draw text fields
    draw = ImageDraw.Draw(base)
    fonts_cfg = config.get("fonts", {})
    fields_cfg = config.get("fields", {})

    values = {
        "name_en": name_en,
        "dob": dob,
        "name_ar": name_ar,
    }

    for key, val in values.items():
        if not val or key not in fields_cfg:
            continue
        fcfg = fields_cfg[key]
        prefix = fcfg.get("prefix", "")
        full_text = f"{prefix}{val}"

        if fcfg.get("rtl", False):
            full_text = shape_rtl_text(full_text)

        font_key = fcfg.get("font", "en")
        font_path = fonts_cfg.get(font_key, "")
        font = load_font(font_path, int(fcfg.get("font_size", 32)))

        x = int(fcfg["x"])
        y = int(fcfg["y"])
        color = fcfg.get("color", "#111111")
        align = fcfg.get("align", "left").lower()

        anchor = "la"
        if align == "right":
            anchor = "ra"
        elif align == "center":
            anchor = "ma"

        draw.text((x, y), full_text, font=font, fill=color, anchor=anchor)

    out = io.BytesIO()
    base.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_calibration_grid(config: dict, step: int = 100) -> bytes:
    """Draws an (x, y) pixel grid over template.png so you can read exact coordinates."""
    template_path = config["template_path"]
    if not os.path.exists(template_path):
        raise FileNotFoundError(f"Template image not found at '{template_path}'.")

    img = Image.open(template_path).convert("RGBA")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = load_font(config.get("fonts", {}).get("en", ""), 18)

    w, h = img.size
    for x in range(0, w, step):
        draw.line([(x, 0), (x, h)], fill=(255, 0, 0, 140), width=1)
        draw.text((x + 4, 4), str(x), fill=(255, 0, 0, 230), font=font)

    for y in range(0, h, step):
        draw.line([(0, y), (w, y)], fill=(0, 120, 255, 140), width=1)
        draw.text((4, y + 4), str(y), fill=(0, 80, 255, 230), font=font)

    # Highlight current configured photo_box in green
    pbox = config.get("photo_box", {})
    if pbox.get("enabled", True):
        px, py = int(pbox["x"]), int(pbox["y"])
        pw, ph = int(pbox["width"]), int(pbox["height"])
        draw.rectangle([(px, py), (px + pw, py + ph)], outline=(0, 200, 0, 230), width=3)

    combined = Image.alpha_composite(img, overlay)
    out = io.BytesIO()
    combined.save(out, format="PNG")
    return out.getvalue()
