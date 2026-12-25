// Lightweight KV session manager (stores only Telegram file_ids and small JSON edits)

const DEFAULT_TTL = 86400; // 24 hours

export function createEmptySession() {
  return {
    plpFileId: null,
    plpFileName: 'edited.plp',
    presetEntryName: 'preset.plp',
    layers: [],       // [{ id, path, text, x, y, fontKey, fontVal }]
    photos: [],       // [{ index, entryName, ext, mime }]
    autoDetected: {}, // { name_en, dob, name_ar }
    pendingTextEdits: {},   // { [layerId]: newFullText }
    pendingPhotoEdits: {},  // { [entryName]: telegramFileId }
    pendingFontEdits: {},   // { [layerId]: fontId }
    layerAliases: {},       // { [aliasUpper]: layerId }
    bijoyMode: false,
    awaiting: null,         // { type: 'text'|'photo'|'bulk'|'arabic_override'|'alias', target: ... }
    draftBulk: null,        // { name_en, dob, name_ar } waiting for confirmation
    updatedAt: Date.now()
  };
}

export async function getSession(env, chatId) {
  const raw = await env.PLP_SESSIONS.get(`user:${chatId}`);
  if (!raw) return createEmptySession();
  try {
    return { ...createEmptySession(), ...JSON.parse(raw) };
  } catch {
    return createEmptySession();
  }
}

export async function saveSession(env, chatId, session) {
  session.updatedAt = Date.now();
  const ttl = Number(env.SESSION_TTL_SECONDS) || DEFAULT_TTL;
  await env.PLP_SESSIONS.put(`user:${chatId}`, JSON.stringify(session), {
    expirationTtl: ttl
  });
}

export async function clearSession(env, chatId) {
  await env.PLP_SESSIONS.delete(`user:${chatId}`);
}
