// Configurable custom .ttf/.otf font registry (GitHub raw URLs or KV)
// Add your own GitHub raw URLs for Bengali, Arabic, or English fonts here.

export const FONT_CATALOG = [
  {
    id: 'roboto_bold',
    label: 'Roboto Bold (EN)',
    fileName: 'Roboto-Bold.ttf',
    url: 'https://raw.githubusercontent.com/google/fonts/main/apache/roboto/static/Roboto-Bold.ttf'
  },
  {
    id: 'montserrat_bold',
    label: 'Montserrat Bold (EN)',
    fileName: 'Montserrat-Bold.ttf',
    url: 'https://raw.githubusercontent.com/google/fonts/main/ofl/montserrat/static/Montserrat-Bold.ttf'
  },
  {
    id: 'cairo_bold',
    label: 'Cairo Bold (AR)',
    fileName: 'Cairo-Bold.ttf',
    url: 'https://raw.githubusercontent.com/google/fonts/main/ofl/cairo/static/Cairo-Bold.ttf'
  },
  {
    id: 'amiri_bold',
    label: 'Amiri Bold (AR)',
    fileName: 'Amiri-Bold.ttf',
    url: 'https://raw.githubusercontent.com/google/fonts/main/ofl/amiri/Amiri-Bold.ttf'
  },
  {
    id: 'noto_bengali_bold',
    label: 'Noto Sans Bengali Bold (BN)',
    fileName: 'NotoSansBengali-Bold.ttf',
    url: 'https://raw.githubusercontent.com/google/fonts/main/ofl/notosansbengali/static/NotoSansBengali-Bold.ttf'
  },
  {
    id: 'hind_siliguri_bold',
    label: 'Hind Siliguri Bold (BN)',
    fileName: 'HindSiliguri-Bold.ttf',
    url: 'https://raw.githubusercontent.com/google/fonts/main/ofl/hindsiliguri/HindSiliguri-Bold.ttf'
  }
];

export function getFontById(fontId) {
  return FONT_CATALOG.find((f) => f.id === fontId) || null;
}

export async function fetchFontBytes(env, font) {
  // Optional KV cache check if you pre-upload custom fonts under key `font:<id>`
  if (env.PLP_SESSIONS) {
    const cached = await env.PLP_SESSIONS.get(`font:${font.id}`, { type: 'arrayBuffer' });
    if (cached) {
      return new Uint8Array(cached);
    }
  }

  const resp = await fetch(font.url);
  if (!resp.ok) {
    throw new Error(`Failed to fetch font ${font.fileName}: HTTP ${resp.status}`);
  }
  const buf = await resp.arrayBuffer();
  return new Uint8Array(buf);
}
