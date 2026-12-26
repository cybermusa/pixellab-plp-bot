"""Custom font catalog loaded on-demand from GitHub raw URLs with local cache."""

import os
import requests

FONT_CACHE_DIR = "/tmp/plp_bot_fonts"

FONT_CATALOG = [
    {
        "id": "roboto_bold",
        "label": "Roboto Bold (English)",
        "file_name": "Roboto-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/apache/roboto/static/Roboto-Bold.ttf",
    },
    {
        "id": "montserrat_bold",
        "label": "Montserrat Bold (English)",
        "file_name": "Montserrat-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/montserrat/static/Montserrat-Bold.ttf",
    },
    {
        "id": "cairo_bold",
        "label": "Cairo Bold (Arabic)",
        "file_name": "Cairo-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/cairo/static/Cairo-Bold.ttf",
    },
    {
        "id": "amiri_bold",
        "label": "Amiri Bold (Arabic)",
        "file_name": "Amiri-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Bold.ttf",
    },
    {
        "id": "noto_bn_bold",
        "label": "Noto Sans Bengali Bold",
        "file_name": "NotoSansBengali-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/notosansbengali/static/NotoSansBengali-Bold.ttf",
    },
    {
        "id": "hind_siliguri_bold",
        "label": "Hind Siliguri Bold (Bengali)",
        "file_name": "HindSiliguri-Bold.ttf",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/hindsiliguri/HindSiliguri-Bold.ttf",
    },
]


def get_font_by_id(font_id: str) -> dict | None:
    for font in FONT_CATALOG:
        if font["id"] == font_id:
            return font
    return None


_MEM_CACHE: dict[str, bytes] = {}
_FAILED_IDS: set[str] = set()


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
        resp = requests.get(font["url"], timeout=6)
        resp.raise_for_status()
        data = resp.content
    except Exception:
        _FAILED_IDS.add(fid)
        raise

    with open(cached_path, "wb") as f:
        f.write(data)
    _MEM_CACHE[fid] = data
    return data
