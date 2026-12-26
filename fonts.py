"""Custom font catalog loaded on-demand from verified GitHub raw URLs with memory + disk cache."""

import os
import requests

FONT_CACHE_DIR = "/tmp/plp_bot_fonts"

FONT_CATALOG = [
    {
        "id": "poppins_bold",
        "label": "Poppins Bold (English)",
        "file_name": "Poppins-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/poppins/Poppins-Bold.ttf",
    },
    {
        "id": "poppins_regular",
        "label": "Poppins Regular (English)",
        "file_name": "Poppins-Regular.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/poppins/Poppins-Regular.ttf",
    },
    {
        "id": "lato_bold",
        "label": "Lato Bold (English)",
        "file_name": "Lato-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/lato/Lato-Bold.ttf",
    },
    {
        "id": "lato_regular",
        "label": "Lato Regular (English)",
        "file_name": "Lato-Regular.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/lato/Lato-Regular.ttf",
    },
    {
        "id": "almarai_bold",
        "label": "Almarai Bold (Arabic Modern)",
        "file_name": "Almarai-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/almarai/Almarai-Bold.ttf",
    },
    {
        "id": "almarai_regular",
        "label": "Almarai Regular (Arabic Modern)",
        "file_name": "Almarai-Regular.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/almarai/Almarai-Regular.ttf",
    },
    {
        "id": "tajawal_bold",
        "label": "Tajawal Bold (Arabic Clean)",
        "file_name": "Tajawal-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/tajawal/Tajawal-Bold.ttf",
    },
    {
        "id": "tajawal_regular",
        "label": "Tajawal Regular (Arabic Clean)",
        "file_name": "Tajawal-Regular.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/tajawal/Tajawal-Regular.ttf",
    },
    {
        "id": "amiri_bold",
        "label": "Amiri Bold (Arabic Classic)",
        "file_name": "Amiri-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Bold.ttf",
    },
    {
        "id": "amiri_regular",
        "label": "Amiri Regular (Arabic Classic)",
        "file_name": "Amiri-Regular.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Regular.ttf",
    },
    {
        "id": "hind_siliguri_bold",
        "label": "Hind Siliguri Bold (Bengali)",
        "file_name": "HindSiliguri-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/hindsiliguri/HindSiliguri-Bold.ttf",
    },
    {
        "id": "hind_siliguri_regular",
        "label": "Hind Siliguri Regular (Bengali)",
        "file_name": "HindSiliguri-Regular.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/hindsiliguri/HindSiliguri-Regular.ttf",
    },
]

_MEM_CACHE: dict[str, bytes] = {}
_FAILED_IDS: set[str] = set()


def get_font_by_id(font_id: str) -> dict | None:
    # Keep legacy IDs mapped cleanly so old sessions never break
    aliases = {
        "cairo_bold": "almarai_bold",
        "cairo_regular": "almarai_regular",
        "roboto_bold": "lato_bold",
        "roboto_regular": "lato_regular",
        "montserrat_bold": "poppins_bold",
        "montserrat_regular": "poppins_regular",
        "noto_bn_bold": "hind_siliguri_bold",
    }
    target = aliases.get(font_id, font_id)
    for font in FONT_CATALOG:
        if font["id"] == target:
            return font
    return None


def fetch_font_bytes(font: dict) -> bytes:
    fid = font["id"]
    if fid in _MEM_CACHE:
        return _MEM_CACHE[fid]
    if fid in _FAILED_IDS:
        raise RuntimeError(f"Font {fid} unavailable")

    os.makedirs(FONT_CACHE_DIR, exist_ok=True)
    cached_path = os.path.join(FONT_CACHE_DIR, font["file_name"])
    if os.path.exists(cached_path):
        with open(cached_path, "rb") as f:
            data = f.read()
        _MEM_CACHE[fid] = data
        return data

    try:
        resp = requests.get(font["url"], timeout=8)
        resp.raise_for_status()
        data = resp.content
    except Exception:
        _FAILED_IDS.add(fid)
        raise

    with open(cached_path, "wb") as f:
        f.write(data)
    _MEM_CACHE[fid] = data
    return data
