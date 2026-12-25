// PixelLab (.plp) ZIP parser, Smart Auto-Detector, and Store-mode (level: 0) re-packer
import { unzipSync, zipSync, strFromU8, strToU8 } from 'fflate';

const IMAGE_EXT_RE = /\.(png|jpe?g|webp)$/i;
const FONT_KEYS = ['font', 'fontPath', 'fontName', 'typeface', 'customFont'];
const X_KEYS = ['x', 'posX', 'tx', 'left', 'translateX'];
const Y_KEYS = ['y', 'posY', 'ty', 'top', 'translateY'];

export function detectImageMime(bytes, entryName = '') {
  if (bytes && bytes.length >= 12) {
    // PNG: 89 50 4E 47
    if (bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) {
      return { ext: 'png', mime: 'image/png' };
    }
    // JPEG: FF D8 FF
    if (bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) {
      return { ext: 'jpg', mime: 'image/jpeg' };
    }
    // WebP: RIFF....WEBP
    if (
      bytes[0] === 0x52 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x46 &&
      bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50
    ) {
      return { ext: 'webp', mime: 'image/webp' };
    }
  }
  const match = entryName.match(IMAGE_EXT_RE);
  if (match) {
    const ext = match[1].toLowerCase() === 'jpeg' ? 'jpg' : match[1].toLowerCase();
    return { ext, mime: ext === 'jpg' ? 'image/jpeg' : `image/${ext}` };
  }
  return null;
}

function readCoord(obj, keys) {
  for (const k of keys) {
    if (typeof obj[k] === 'number' && Number.isFinite(obj[k])) return obj[k];
  }
  if (obj.position && typeof obj.position === 'object') {
    for (const k of keys) {
      if (typeof obj.position[k] === 'number' && Number.isFinite(obj.position[k])) {
        return obj.position[k];
      }
    }
  }
  return null;
}

function findFontField(obj) {
  for (const k of FONT_KEYS) {
    if (typeof obj[k] === 'string') {
      return { fontKey: k, fontVal: obj[k] };
    }
  }
  return { fontKey: null, fontVal: null };
}

function extractTextLayersFromJson(root) {
  const layers = [];

  function walk(node, path) {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) {
      for (let i = 0; i < node.length; i++) {
        walk(node[i], [...path, i]);
      }
      return;
    }

    // Standard PixelLab text objects contain a string `text` property
    if (typeof node.text === 'string' && node.text.trim().length > 0) {
      const { fontKey, fontVal } = findFontField(node);
      layers.push({
        id: layers.length,
        path: [...path, 'text'],
        parentPath: [...path],
        text: node.text,
        x: readCoord(node, X_KEYS),
        y: readCoord(node, Y_KEYS),
        fontKey,
        fontVal
      });
    }

    for (const key of Object.keys(node)) {
      if (key === 'text') continue;
      const val = node[key];
      if (val && typeof val === 'object') {
        walk(val, [...path, key]);
      }
    }
  }

  walk(root, []);
  return layers;
}

function tryParseJsonBytes(bytes) {
  if (!bytes || bytes.length === 0) return null;
  // Skip obvious binary files (PNG, JPEG, TTF, OTF, etc.)
  if (bytes[0] === 0x89 || bytes[0] === 0xff || bytes[0] === 0x00) return null;
  try {
    const text = strFromU8(bytes).trim();
    if (!text.startsWith('{') && !text.startsWith('[')) return null;
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function findPresetEntry(files) {
  const names = Object.keys(files).filter((n) => !n.endsWith('/'));

  // 1. Priority match by common PixelLab filenames
  const priorityMatchers = [
    (n) => /(^|\/)preset\.plp$/i.test(n),
    (n) => /(^|\/)(preset|project|data|text)(\.json|\.txt|\.plp)?$/i.test(n),
    (n) => /\.(plp|json)$/i.test(n)
  ];

  for (const matchFn of priorityMatchers) {
    for (const name of names) {
      if (!matchFn(name)) continue;
      const parsed = tryParseJsonBytes(files[name]);
      if (parsed) return { entryName: name, json: parsed };
    }
  }

  // 2. Content-based fallback: scan every non-image/non-font file for valid JSON
  for (const name of names) {
    if (/\.(png|jpe?g|webp|ttf|otf|woff2?)$/i.test(name)) continue;
    if (detectImageMime(files[name], name)) continue;
    const parsed = tryParseJsonBytes(files[name]);
    if (parsed) return { entryName: name, json: parsed };
  }

  return null;
}

export function parsePlpArchive(plpBytes) {
  const files = unzipSync(plpBytes);
  const found = findPresetEntry(files);

  if (!found) {
    const summary = Object.entries(files)
      .filter(([name]) => !name.endsWith('/'))
      .slice(0, 15)
      .map(([name, bytes]) => {
        const kb = (bytes.length / 1024).toFixed(1);
        const head = Array.from(bytes.slice(0, 4))
          .map((b) => b.toString(16).padStart(2, '0'))
          .join(' ');
        return `${name} (${kb}KB, hex:${head})`;
      })
      .join('\n');
    throw new Error(`No JSON preset found.\nArchive entries:\n${summary}`);
  }

  const { entryName: presetEntryName, json: presetJson } = found;
  const layers = extractTextLayersFromJson(presetJson);

  const photos = [];
  for (const [entryName, bytes] of Object.entries(files)) {
    if (entryName === presetEntryName || entryName.endsWith('/')) continue;
    if (/\.(ttf|otf|plp|json|txt)$/i.test(entryName)) continue;
    const info = detectImageMime(bytes, entryName);
    if (info) {
      photos.push({
        index: photos.length + 1,
        entryName,
        ext: info.ext,
        mime: info.mime,
        size: bytes.length
      });
    }
  }

  const autoDetected = detectCoreFields(layers);

  return {
    presetEntryName,
    layers,
    photos,
    autoDetected,
    files
  };
}

// Helper: find nearest adjacent text layer on approximately the same horizontal row
function findAdjacentLayer(labelLayer, layers, direction, filterFn = null) {
  if (labelLayer.x === null || labelLayer.y === null) return null;
  const ROW_TOLERANCE = 60;

  const candidates = layers.filter((other) => {
    if (other.id === labelLayer.id) return false;
    if (other.x === null || other.y === null) return false;
    if (Math.abs(other.y - labelLayer.y) > ROW_TOLERANCE) return false;
    if (filterFn && !filterFn(other.text)) return false;
    if (direction === 'right') return other.x > labelLayer.x;
    if (direction === 'left') return other.x < labelLayer.x;
    return true;
  });

  if (candidates.length === 0) return null;

  candidates.sort((a, b) => {
    const distA = Math.abs(a.x - labelLayer.x) + Math.abs(a.y - labelLayer.y) * 2;
    const distB = Math.abs(b.x - labelLayer.x) + Math.abs(b.y - labelLayer.y) * 2;
    return distA - distB;
  });

  return candidates[0];
}

// Smart Auto-Detector for English Name, Date of Birth, and Arabic Name
// Supports BOTH single-layer ("Name: Musa Talukder") and split adjacent layers ("Name:" + "Musa Talukder")
export function detectCoreFields(layers) {
  const result = {
    name_en: null,
    dob: null,
    name_ar: null
  };

  // 1. Detect English Name
  for (const layer of layers) {
    const t = layer.text;
    const inlineMatch = t.match(/^(\s*(?:full\s*)?name\s*[:\-]\s*)(.+)$/i);
    if (inlineMatch) {
      result.name_en = {
        layerId: layer.id,
        prefix: inlineMatch[1],
        currentValue: inlineMatch[2].trim()
      };
      break;
    }
    const labelOnly = /^\s*(?:full\s*)?name\s*[:\-]?\s*$/i.test(t);
    if (labelOnly) {
      const adj = findAdjacentLayer(layer, layers, 'right', (txt) => /[A-Za-z]/.test(txt));
      if (adj) {
        result.name_en = {
          layerId: adj.id,
          prefix: '',
          currentValue: adj.text.trim()
        };
        break;
      }
    }
  }

  // 2. Detect Date of Birth (handles typos like "Date f Birth :")
  const dobLabelRe = /^(\s*(?:date\s*(?:of|f)?\s*birth|d\.?\s*o\.?\s*b\.?|birth\s*date)\s*[:\-]\s*)(.+)$/i;
  const dobLabelOnlyRe = /^\s*(?:date\s*(?:of|f)?\s*birth|d\.?\s*o\.?\s*b\.?|birth\s*date)\s*[:\-]?\s*$/i;
  const datePatternRe = /\b(?:\d{1,2}[\/\-.]\d{1,2}[\/\-.]\d{2,4}|\d{4}[\/\-.]\d{1,2}[\/\-.]\d{1,2})\b/;

  for (const layer of layers) {
    const t = layer.text;
    const inlineMatch = t.match(dobLabelRe);
    if (inlineMatch) {
      result.dob = {
        layerId: layer.id,
        prefix: inlineMatch[1],
        currentValue: inlineMatch[2].trim()
      };
      break;
    }
    if (dobLabelOnlyRe.test(t)) {
      const adj = findAdjacentLayer(layer, layers, 'right', (txt) => /\d/.test(txt));
      if (adj) {
        result.dob = {
          layerId: adj.id,
          prefix: '',
          currentValue: adj.text.trim()
        };
        break;
      }
    }
  }

  if (!result.dob) {
    for (const layer of layers) {
      if (datePatternRe.test(layer.text)) {
        result.dob = {
          layerId: layer.id,
          prefix: '',
          currentValue: layer.text.trim()
        };
        break;
      }
    }
  }

  // 3. Detect Arabic Name (الاسم / الإسم)
  const arInlineRe = /^(\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]\s*)(.+)$/;
  const arLabelOnlyRe = /^\s*(?:الاسم|الإسم|اسم|الاسم\s*الكامل|الإسم\s*الكامل)\s*[:\-]?\s*$/;
  const hasArabic = (txt) => /[\u0600-\u06FF]/.test(txt);

  for (const layer of layers) {
    const t = layer.text;
    const inlineMatch = t.match(arInlineRe);
    if (inlineMatch) {
      result.name_ar = {
        layerId: layer.id,
        prefix: inlineMatch[1],
        currentValue: inlineMatch[2].trim()
      };
      break;
    }
    if (arLabelOnlyRe.test(t)) {
      const adj =
        findAdjacentLayer(layer, layers, 'left', hasArabic) ||
        findAdjacentLayer(layer, layers, 'any', hasArabic);
      if (adj) {
        result.name_ar = {
          layerId: adj.id,
          prefix: '',
          currentValue: adj.text.trim()
        };
        break;
      }
    }
  }

  return result;
}

function setByPath(root, path, value) {
  let curr = root;
  for (let i = 0; i < path.length - 1; i++) {
    if (curr == null) return false;
    curr = curr[path[i]];
  }
  if (curr == null) return false;
  curr[path[path.length - 1]] = value;
  return true;
}

function getByPath(root, path) {
  let curr = root;
  for (let i = 0; i < path.length; i++) {
    if (curr == null) return undefined;
    curr = curr[path[i]];
  }
  return curr;
}

// One-pass export: applies all text, photo, and font edits and re-packs at level 0 (Store mode)
export function applyEditsAndRepack(plpBytes, session, photoBytesMap, fontBytesMap) {
  const files = unzipSync(plpBytes);
  const presetName = session.presetEntryName;
  if (!presetName || !files[presetName]) {
    throw new Error('Original preset file missing during export.');
  }

  const presetJson = JSON.parse(strFromU8(files[presetName]));

  // 1. Apply pending text edits (preserves all original styles, colors, shadows, RTL, positions)
  for (const [layerIdStr, newText] of Object.entries(session.pendingTextEdits || {})) {
    const layer = session.layers.find((l) => String(l.id) === String(layerIdStr));
    if (layer && layer.path) {
      setByPath(presetJson, layer.path, newText);
    }
  }

  // 2. Apply pending font edits and embed .ttf/.otf files into the archive
  const hasFontsFolder = Object.keys(files).some((k) => k.startsWith('fonts/'));
  for (const [layerIdStr, fontMeta] of Object.entries(fontBytesMap || {})) {
    const layer = session.layers.find((l) => String(l.id) === String(layerIdStr));
    if (!layer || !layer.parentPath) continue;

    const archiveFontPath = hasFontsFolder ? `fonts/${fontMeta.fileName}` : fontMeta.fileName;
    files[archiveFontPath] = fontMeta.bytes;

    const parentObj = getByPath(presetJson, layer.parentPath);
    if (parentObj && typeof parentObj === 'object') {
      const keyToUse = layer.fontKey || 'font';
      parentObj[keyToUse] = archiveFontPath;
    }
  }

  // 3. Apply pending photo replacements
  for (const [entryName, newPhotoBytes] of Object.entries(photoBytesMap || {})) {
    if (files[entryName]) {
      files[entryName] = newPhotoBytes;
    }
  }

  // 4. Write updated preset back into archive
  files[presetName] = strToU8(JSON.stringify(presetJson));

  // 5. Re-pack using level: 0 (Store mode) to stay well within Cloudflare Workers 10ms CPU limit
  return zipSync(files, { level: 0 });
}