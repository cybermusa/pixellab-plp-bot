// Free, non-AI translation & transliteration helper
// Uses Google Translate public gtx endpoint with MyMemory fallback.

export async function translateText(text, sourceLang = 'en', targetLang = 'ar') {
  const cleaned = (text || '').trim();
  if (!cleaned) return '';

  // 1. Primary: Google Translate public gtx endpoint (no API key, no AI)
  try {
    const url =
      'https://translate.googleapis.com/translate_a/single' +
      `?client=gtx&sl=${encodeURIComponent(sourceLang)}` +
      `&tl=${encodeURIComponent(targetLang)}&dt=t&q=${encodeURIComponent(cleaned)}`;
    const resp = await fetch(url, {
      headers: { 'User-Agent': 'Mozilla/5.0' }
    });
    if (resp.ok) {
      const data = await resp.json();
      if (Array.isArray(data) && Array.isArray(data[0])) {
        const joined = data[0].map((part) => (Array.isArray(part) ? part[0] : '')).join('').trim();
        if (joined) return joined;
      }
    }
  } catch {
    // Fall through to backup endpoint
  }

  // 2. Fallback: MyMemory free translation endpoint
  try {
    const url =
      'https://api.mymemory.translated.net/get' +
      `?q=${encodeURIComponent(cleaned)}&langpair=${encodeURIComponent(sourceLang)}|${encodeURIComponent(targetLang)}`;
    const resp = await fetch(url);
    if (resp.ok) {
      const data = await resp.json();
      const translated = data?.responseData?.translatedText?.trim();
      if (translated) return translated;
    }
  } catch {
    // Ignore
  }

  return cleaned;
}

export async function englishNameToArabic(englishName) {
  return translateText(englishName, 'en', 'ar');
}
