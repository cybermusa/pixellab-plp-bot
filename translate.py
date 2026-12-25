"""Free, non-AI English-to-Arabic transliteration/translation helper."""

import requests


def translate_text(text: str, source_lang: str = "en", target_lang: str = "ar") -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        return ""

    # 1. Primary: Google Translate public gtx endpoint (no API key, no AI)
    try:
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={
                "client": "gtx",
                "sl": source_lang,
                "tl": target_lang,
                "dt": "t",
                "q": cleaned,
            },
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if resp.ok:
            data = resp.json()
            if isinstance(data, list) and data and isinstance(data[0], list):
                joined = "".join(
                    part[0] for part in data[0] if isinstance(part, list) and part
                ).strip()
                if joined:
                    return joined
    except Exception:
        pass

    # 2. Fallback: MyMemory free endpoint
    try:
        resp = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": cleaned, "langpair": f"{source_lang}|{target_lang}"},
            timeout=10,
        )
        if resp.ok:
            translated = (
                resp.json().get("responseData", {}).get("translatedText", "").strip()
            )
            if translated:
                return translated
    except Exception:
        pass

    return cleaned


def english_name_to_arabic(english_name: str) -> str:
    return translate_text(english_name, "en", "ar")
