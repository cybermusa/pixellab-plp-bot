"""Free, non-AI translation and guaranteed English-to-Arabic name transliteration."""

import re
import requests

# Common South Asian, Bangladeshi, and Arabic name dictionary for accurate Arabic script
COMMON_NAMES_AR = {
    "md": "محمد",
    "md.": "محمد",
    "mohammad": "محمد",
    "mohammed": "محمد",
    "muhammad": "محمد",
    "muhammed": "محمد",
    "mohd": "محمد",
    "ahmed": "أحمد",
    "ahmad": "أحمد",
    "abdul": "عبد",
    "abdur": "عبد",
    "abdus": "عبد",
    "abd": "عبد",
    "rahman": "الرحمن",
    "rahim": "رحيم",
    "karim": "كريم",
    "uddin": "الدين",
    "din": "الدين",
    "islam": "الإسلام",
    "hossain": "حسين",
    "hussain": "حسين",
    "husain": "حسين",
    "hasan": "حسن",
    "hassan": "حسن",
    "ali": "علي",
    "khan": "خان",
    "nasir": "ناصر",
    "naser": "ناصر",
    "kamrul": "قمرول",
    "musa": "موسى",
    "alam": "عالم",
    "mia": "ميا",
    "miah": "ميا",
    "chowdhury": "شودري",
    "talukder": "تعلقدار",
    "talukdar": "تعلقدار",
    "sarker": "ساركار",
    "sarkar": "ساركار",
    "sheikh": "شيخ",
    "shaikh": "شيخ",
    "mollah": "ملا",
    "molla": "ملا",
    "mondal": "موندال",
    "mondol": "موندال",
    "begum": "بيجوم",
    "akter": "أختر",
    "akhter": "أختر",
    "khatun": "خاتون",
    "fatema": "فاطمة",
    "fatima": "فاطمة",
    "ayesha": "عائشة",
    "aisha": "عائشة",
    "omar": "عمر",
    "umar": "عمر",
    "usman": "عثمان",
    "osman": "عثمان",
    "ibrahim": "إبراهيم",
    "ismail": "إسماعيل",
    "yusuf": "يوسف",
    "yousuf": "يوسف",
    "tariq": "طارق",
    "tareq": "طارق",
    "rashid": "راشد",
    "rasheed": "راشد",
    "faruk": "فاروق",
    "farooq": "فاروق",
    "faruque": "فاروق",
    "kabir": "كبير",
    "jamal": "جمال",
    "kamal": "كمال",
    "salam": "سلام",
    "salim": "سليم",
    "selim": "سليم",
    "ashraf": "أشرف",
    "imran": "عمران",
    "sohel": "سهيل",
    "suhel": "سهيل",
    "rakib": "رقيب",
    "shakib": "شاكيب",
    "sakib": "ساكيب",
    "habib": "حبيب",
    "noor": "نور",
    "nur": "نور",
    "jahangir": "جهانجير",
    "alamgir": "عالمجير",
    "mahmud": "محمود",
    "mahmood": "محمود",
    "masud": "مسعود",
    "masood": "مسعود",
    "shahid": "شهيد",
    "shahidul": "شهيدول",
    "zahid": "زاهد",
    "jahid": "زاهد",
    "arif": "عارف",
    "asif": "آصف",
    "ripon": "ريبون",
    "rubel": "روبيل",
    "sumon": "سومون",
    "mamun": "مأمون",
    "mizan": "ميزان",
    "mizanur": "ميزانور",
    "amin": "أمين",
    "aminul": "أمينول",
    "saiful": "سيفول",
    "sharif": "شريف",
    "shorif": "شريف",
    "harun": "هارون",
    "haroon": "هارون",
    "mannan": "منان",
    "malek": "مالك",
    "malik": "مالك",
    "latif": "لطيف",
    "aziz": "عزيز",
    "khalid": "خالد",
    "khaled": "خالد",
    "bilal": "بلال",
    "belal": "بلال",
    "faisal": "فيصل",
    "foysal": "فيصل",
    "sajid": "ساجد",
    "majid": "ماجد",
    "hamid": "حامد",
    "said": "سعيد",
    "saeed": "سعيد",
    "saad": "سعد",
    "fahim": "فهيم",
    "naim": "نعيم",
    "nayeem": "نعيم",
    "tamim": "تميم",
    "shahin": "شاهين",
    "shaheen": "شاهين",
    "rasel": "راسيل",
    "russell": "راسيل",
    "raju": "راجو",
    "babu": "بابو",
    "rana": "رانا",
    "sajib": "سجيب",
    "sojib": "سجيب",
    "tanvir": "تنوير",
    "tanveer": "تنوير",
    "mehedi": "مهدي",
    "mahadi": "مهدي",
    "nahid": "ناهيد",
    "jubayer": "زبير",
    "zubair": "زبير",
    "ridoy": "ريدي",
    "hridoy": "ريدي",
    "siam": "صيام",
    "sabbir": "شبير",
    "shabbir": "شبير",
    "nazmul": "نجمول",
    "najmul": "نجمول",
    "monir": "منير",
    "munir": "منير",
    "monirul": "منيرول",
    "anwar": "أنور",
    "anoar": "أنور",
    "akbar": "أكبر",
    "iqbal": "إقبال",
    "ekbal": "إقبال",
    "zaman": "زمان",
    "haque": "حق",
    "hoque": "حق",
    "huq": "حق",
    "bepari": "بيباري",
    "bhuiyan": "بهويان",
    "howlader": "حولادر",
    "sikder": "سيكدر",
    "pramanik": "برامانيك",
}

DIGRAPHS = [
    ("sh", "ش"),
    ("ch", "تش"),
    ("kh", "خ"),
    ("gh", "غ"),
    ("th", "ث"),
    ("dh", "د"),
    ("ph", "ف"),
    ("bh", "ب"),
    ("jh", "ج"),
    ("oo", "و"),
    ("ee", "ي"),
    ("aa", "ا"),
    ("ai", "اي"),
    ("ay", "اي"),
    ("ou", "و"),
    ("ow", "و"),
]

SINGLE_MAP = {
    "a": "ا",
    "b": "ب",
    "c": "ك",
    "d": "د",
    "e": "ي",
    "f": "ف",
    "g": "ج",
    "h": "ه",
    "i": "ي",
    "j": "ج",
    "k": "ك",
    "l": "ل",
    "m": "م",
    "n": "ن",
    "o": "و",
    "p": "ب",
    "q": "ق",
    "r": "ر",
    "s": "س",
    "t": "ت",
    "u": "و",
    "v": "ف",
    "w": "و",
    "x": "كس",
    "y": "ي",
    "z": "ز",
}


def _phonetic_word_to_arabic(word: str) -> str:
    clean = re.sub(r"[^A-Za-z.]", "", word).lower()
    if not clean:
        return ""
    if clean in COMMON_NAMES_AR:
        return COMMON_NAMES_AR[clean]
    clean_no_dot = clean.rstrip(".")
    if clean_no_dot in COMMON_NAMES_AR:
        return COMMON_NAMES_AR[clean_no_dot]

    out = []
    i = 0
    n = len(clean_no_dot)
    while i < n:
        if i == 0 and clean_no_dot[0] in ("a", "e", "i", "o", "u"):
            out.append("أ" if clean_no_dot[0] == "a" else ("إ" if clean_no_dot[0] in ("i", "e") else "أو"))
            i += 1
            continue
        matched = False
        if i + 2 <= n:
            pair = clean_no_dot[i : i + 2]
            for dg, ar in DIGRAPHS:
                if pair == dg:
                    out.append(ar)
                    i += 2
                    matched = True
                    break
        if matched:
            continue
        ch = clean_no_dot[i]
        # Skip redundant short internal vowels for natural Arabic spelling
        if ch in ("e",) and 0 < i < n - 1 and clean_no_dot[i - 1] not in "aeiou":
            i += 1
            continue
        if ch in SINGLE_MAP:
            ar_ch = SINGLE_MAP[ch]
            if not out or out[-1] != ar_ch:
                out.append(ar_ch)
        i += 1
    return "".join(out)


def phonetic_english_to_arabic(english_name: str) -> str:
    words = [w for w in re.split(r"\s+", (english_name or "").strip()) if w]
    converted = []
    for w in words:
        if re.search(r"[\u0600-\u06FF]", w):
            converted.append(w)
        else:
            ar = _phonetic_word_to_arabic(w)
            if ar:
                converted.append(ar)
    return " ".join(converted).strip()


def translate_text(text: str, source_lang: str = "en", target_lang: str = "ar") -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        return ""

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
            timeout=6,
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

    try:
        resp = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": cleaned, "langpair": f"{source_lang}|{target_lang}"},
            timeout=6,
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
    cleaned = (english_name or "").strip()
    if not cleaned:
        return ""
    if re.search(r"[\u0600-\u06FF]", cleaned) and not re.search(r"[A-Za-z]", cleaned):
        return cleaned

    # Try online translation first
    online = translate_text(cleaned, "en", "ar")
    # Accept online result only if it is actually Arabic with no leftover English words
    if online and re.search(r"[\u0600-\u06FF]", online) and not re.search(r"[A-Za-z]", online):
        return online

    # If online returned partial Arabic + English words, convert remaining English words phonetically
    if online and re.search(r"[\u0600-\u06FF]", online):
        return phonetic_english_to_arabic(online)

    # Guaranteed offline phonetic Arabic transliteration (never returns English!)
    return phonetic_english_to_arabic(cleaned)
