// Cloudflare Workers Entry Point for PixelLab (.plp) Telegram Bot (Zero-AI)
import { TelegramClient, escapeHtml } from './telegram.js';
import { getSession, saveSession, clearSession, createEmptySession } from './kv.js';
import { parsePlpArchive, applyEditsAndRepack } from './plp.js';
import { unicodeToBijoy } from './bijoy.js';
import { englishNameToArabic, translateText } from './translate.js';
import { FONT_CATALOG, getFontById, fetchFontBytes } from './fonts.js';

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === 'GET' && url.pathname === '/') {
      return new Response('PixelLab PLP Editor Bot is running on Cloudflare Workers.', {
        status: 200
      });
    }

    if (request.method !== 'POST') {
      return new Response('Method Not Allowed', { status: 405 });
    }

    // Optional Telegram webhook secret token verification
    if (env.WEBHOOK_SECRET && env.WEBHOOK_SECRET !== 'change-this-to-a-random-string') {
      const headerSecret = request.headers.get('X-Telegram-Bot-Api-Secret-Token');
      if (headerSecret !== env.WEBHOOK_SECRET) {
        return new Response('Unauthorized', { status: 401 });
      }
    }

    try {
      const update = await request.json();
      const tg = new TelegramClient(env.TELEGRAM_BOT_TOKEN);
      await handleUpdate(tg, env, update);
      return new Response('OK', { status: 200 });
    } catch (err) {
      console.error('Webhook error:', err);
      return new Response('OK', { status: 200 });
    }
  }
};

function buildMainMenuKeyboard(session) {
  const pendingCount =
    Object.keys(session.pendingTextEdits).length +
    Object.keys(session.pendingPhotoEdits).length +
    Object.keys(session.pendingFontEdits).length;

  const hasAuto = Boolean(
    session.autoDetected?.name_en ||
    session.autoDetected?.dob ||
    session.autoDetected?.name_ar
  );

  const rows = [];
  if (hasAuto) {
    rows.push([{ text: 'Quick Edit (Name + DOB + Auto Arabic)', callback_data: 'menu:quick' }]);
  }
  rows.push([
    { text: 'Edit Text', callback_data: 'menu:text' },
    { text: 'Replace Photo', callback_data: 'menu:photo' }
  ]);
  rows.push([
    { text: 'Change Font', callback_data: 'menu:font' },
    { text: `Export PLP (${pendingCount})`, callback_data: 'action:export' }
  ]);
  rows.push([
    { text: 'Bulk / Placeholder Mode', callback_data: 'menu:bulk' },
    { text: `Bijoy: ${session.bijoyMode ? 'ON' : 'OFF'}`, callback_data: 'toggle:bijoy' }
  ]);

  return { inline_keyboard: rows };
}

function getLayerDisplayText(session, layer) {
  return session.pendingTextEdits[layer.id] ?? layer.text;
}

function truncateLabel(text, maxLen = 36) {
  const oneLine = String(text || '').replace(/\s+/g, ' ').trim();
  return oneLine.length > maxLen ? `${oneLine.slice(0, maxLen - 1)}...` : oneLine;
}

function buildSummaryText(session) {
  const lines = [
    `<b>Loaded:</b> <code>${escapeHtml(session.plpFileName)}</code>`,
    `Found <b>${session.layers.length}</b> text layers and <b>${session.photos.length}</b> images.`
  ];

  const ad = session.autoDetected || {};
  if (ad.name_en || ad.dob || ad.name_ar) {
    lines.push('');
    lines.push('<b>Auto-Detected Fields:</b>');
    if (ad.name_en) {
      const current = getLayerDisplayText(session, session.layers[ad.name_en.layerId]);
      lines.push(`- English Name: <code>${escapeHtml(current)}</code>`);
    }
    if (ad.dob) {
      const current = getLayerDisplayText(session, session.layers[ad.dob.layerId]);
      lines.push(`- Date of Birth: <code>${escapeHtml(current)}</code>`);
    }
    if (ad.name_ar) {
      const current = getLayerDisplayText(session, session.layers[ad.name_ar.layerId]);
      lines.push(`- Arabic Name: <code>${escapeHtml(current)}</code>`);
    }
  }

  lines.push('');
  lines.push('Select an option below:');
  return lines.join('\n');
}

async function handleUpdate(tg, env, update) {
  if (update.callback_query) {
    await handleCallback(tg, env, update.callback_query);
    return;
  }
  if (update.message) {
    await handleMessage(tg, env, update.message);
  }
}

async function handleMessage(tg, env, msg) {
  const chatId = msg.chat.id;
  const text = (msg.text || '').trim();

  if (text === '/start' || text === '/help') {
    await tg.sendMessage(
      chatId,
      [
        '<b>PixelLab (.plp) Editor Bot</b>',
        'Upload any <code>.plp</code> file to get started.',
        '',
        '<b>Quick Edit Structure (after uploading .plp):</b>',
        '<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>',
        'Arabic name is auto-filled from English Name, with a preview before export.',
        'Optional 3rd line to override Arabic manually:',
        '<pre>Arabic: رحيم أحمد</pre>',
        '',
        'Commands: /menu, /reset'
      ].join('\n')
    );
    return;
  }

  if (text === '/reset') {
    await clearSession(env, chatId);
    await tg.sendMessage(chatId, 'Session cleared. Upload a new <code>.plp</code> file anytime.');
    return;
  }

  const session = await getSession(env, chatId);

  if (text === '/menu') {
    if (!session.plpFileId) {
      await tg.sendMessage(chatId, 'No active .plp file. Please upload a <code>.plp</code> file first.');
      return;
    }
    await tg.sendMessage(chatId, buildSummaryText(session), {
      reply_markup: buildMainMenuKeyboard(session)
    });
    return;
  }

  // 1. User uploaded a .plp document
  if (msg.document && /\.plp$/i.test(msg.document.file_name || '')) {
    await handlePlpUpload(tg, env, chatId, msg.document);
    return;
  }

  // 2. User sent a photo while awaiting photo replacement
  if (session.awaiting?.type === 'photo' && (msg.photo || msg.document)) {
    const fileId = msg.photo
      ? msg.photo[msg.photo.length - 1].file_id
      : msg.document.file_id;
    const targetEntry = session.awaiting.target;
    session.pendingPhotoEdits[targetEntry] = fileId;
    session.awaiting = null;
    await saveSession(env, chatId, session);

    await tg.sendMessage(
      chatId,
      `Photo queued for replacement (<code>${escapeHtml(targetEntry)}</code>).\nTap <b>Export PLP</b> when ready.`,
      { reply_markup: buildMainMenuKeyboard(session) }
    );
    return;
  }

  // 3. User sent text while awaiting a specific edit
  if (text && session.plpFileId) {
    if (session.awaiting?.type === 'text') {
      const layerId = session.awaiting.target;
      const finalVal = session.bijoyMode ? unicodeToBijoy(text) : text;
      session.pendingTextEdits[layerId] = finalVal;
      session.awaiting = null;
      await saveSession(env, chatId, session);

      await tg.sendMessage(
        chatId,
        `Updated layer #${layerId + 1} to:\n<code>${escapeHtml(finalVal)}</code>`,
        { reply_markup: buildMainMenuKeyboard(session) }
      );
      return;
    }

    if (session.awaiting?.type === 'arabic_override') {
      if (session.draftBulk) {
        session.draftBulk.name_ar = text;
        session.awaiting = null;
        await saveSession(env, chatId, session);
        await sendBulkPreview(tg, chatId, session);
        return;
      }
    }

    if (session.awaiting?.type === 'quick' || session.awaiting?.type === 'bulk' || looksLikeKeyValueInput(text)) {
      await handleKeyValueInput(tg, env, chatId, session, text);
      return;
    }
  }

  if (!session.plpFileId) {
    await tg.sendMessage(chatId, 'Please upload a <code>.plp</code> file first.');
  } else {
    await tg.sendMessage(chatId, 'Choose an action from the menu below, or send <code>Name: ...</code> and <code>DOB: ...</code> lines.', {
      reply_markup: buildMainMenuKeyboard(session)
    });
  }
}

async function handlePlpUpload(tg, env, chatId, doc) {
  await tg.sendMessage(chatId, 'Reading your <code>.plp</code> file...');
  try {
    const plpBytes = await tg.downloadFileBytes(doc.file_id);
    const parsed = parsePlpArchive(plpBytes);

    const session = createEmptySession();
    session.plpFileId = doc.file_id;
    session.plpFileName = doc.file_name || 'project.plp';
    session.presetEntryName = parsed.presetEntryName;
    session.layers = parsed.layers;
    session.photos = parsed.photos;
    session.autoDetected = parsed.autoDetected;

    await saveSession(env, chatId, session);

    await tg.sendMessage(chatId, buildSummaryText(session), {
      reply_markup: buildMainMenuKeyboard(session)
    });
  } catch (err) {
    await tg.sendMessage(
      chatId,
      `Could not parse this <code>.plp</code> file.\nError: <code>${escapeHtml(err.message)}</code>`
    );
  }
}

async function handleCallback(tg, env, cb) {
  const chatId = cb.message.chat.id;
  const messageId = cb.message.message_id;
  const data = cb.data || '';
  await tg.answerCallbackQuery(cb.id);

  const session = await getSession(env, chatId);
  if (!session.plpFileId) {
    await tg.sendMessage(chatId, 'Session expired. Please upload your <code>.plp</code> file again.');
    return;
  }

  if (data === 'menu:main') {
    session.awaiting = null;
    await saveSession(env, chatId, session);
    await tg.editMessageText(chatId, messageId, buildSummaryText(session), {
      reply_markup: buildMainMenuKeyboard(session)
    });
    return;
  }

  if (data === 'toggle:bijoy') {
    session.bijoyMode = !session.bijoyMode;
    await saveSession(env, chatId, session);
    await tg.editMessageText(chatId, messageId, buildSummaryText(session), {
      reply_markup: buildMainMenuKeyboard(session)
    });
    return;
  }

  if (data === 'menu:quick') {
    session.awaiting = { type: 'quick' };
    await saveSession(env, chatId, session);
    await tg.editMessageText(
      chatId,
      messageId,
      [
        '<b>Quick Edit Mode (Auto Arabic)</b>',
        'Send your new details in this format:',
        '',
        '<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>',
        'Arabic name will be auto-generated from English Name.',
        'If you want a custom Arabic name, add a 3rd line: <code>Arabic: ...</code>'
      ].join('\n'),
      { reply_markup: { inline_keyboard: [[{ text: 'Back to Menu', callback_data: 'menu:main' }]] } }
    );
    return;
  }

  if (data === 'menu:bulk') {
    session.awaiting = { type: 'bulk' };
    await saveSession(env, chatId, session);
    await tg.editMessageText(
      chatId,
      messageId,
      [
        '<b>Bulk / Placeholder Edit Mode</b>',
        'Send one or more <code>Key: Value</code> lines in a single message.',
        '',
        'Supported keys:',
        '- Auto fields: <code>Name:</code>, <code>DOB:</code>, <code>Arabic:</code>',
        '- Placeholders inside template: <code>TITLE:</code>, <code>NAME_EN:</code>, <code>NAME_AR:</code>, <code>DATE:</code> (matches <code>{KEY}</code>)',
        '- Direct layer number: <code>L1: New Text</code>, <code>L2: New Text</code>'
      ].join('\n'),
      { reply_markup: { inline_keyboard: [[{ text: 'Back to Menu', callback_data: 'menu:main' }]] } }
    );
    return;
  }

  if (data === 'menu:text') {
    const buttons = session.layers.map((layer) => {
      const current = getLayerDisplayText(session, layer);
      return [{
        text: `${layer.id + 1}. ${truncateLabel(current)}`,
        callback_data: `edit_text:${layer.id}`
      }];
    });
    buttons.push([{ text: 'Back to Menu', callback_data: 'menu:main' }]);

    await tg.editMessageText(
      chatId,
      messageId,
      `<b>Select a text layer to edit</b> (Bijoy mode: <b>${session.bijoyMode ? 'ON' : 'OFF'}</b>):`,
      { reply_markup: { inline_keyboard: buttons } }
    );
    return;
  }

  if (data.startsWith('edit_text:')) {
    const layerId = Number(data.split(':')[1]);
    const layer = session.layers.find((l) => l.id === layerId);
    if (!layer) return;

    session.awaiting = { type: 'text', target: layerId };
    await saveSession(env, chatId, session);

    const current = getLayerDisplayText(session, layer);
    await tg.editMessageText(
      chatId,
      messageId,
      `<b>Editing Layer #${layerId + 1}</b>\nCurrent text:\n<code>${escapeHtml(current)}</code>\n\nSend the new text now:`,
      { reply_markup: { inline_keyboard: [[{ text: 'Cancel', callback_data: 'menu:text' }]] } }
    );
    return;
  }

  if (data === 'menu:photo') {
    if (!session.photos.length) {
      await tg.editMessageText(chatId, messageId, 'No embedded images found in this .plp file.', {
        reply_markup: { inline_keyboard: [[{ text: 'Back to Menu', callback_data: 'menu:main' }]] }
      });
      return;
    }

    await tg.sendMessage(chatId, `Loading ${session.photos.length} image preview(s)...`);
    const plpBytes = await tg.downloadFileBytes(session.plpFileId);
    const parsed = parsePlpArchive(plpBytes);

    const maxPreviews = Math.min(session.photos.length, 8);
    for (let i = 0; i < maxPreviews; i++) {
      const p = session.photos[i];
      const imgBytes = parsed.files[p.entryName];
      if (!imgBytes) continue;
      await tg.sendPhotoBytes(
        chatId,
        imgBytes,
        `photo_${p.index}.${p.ext}`,
        p.mime,
        `<b>Photo ${p.index}</b> (<code>${escapeHtml(p.entryName)}</code>)`,
        {
          inline_keyboard: [[
            { text: `Replace Photo ${p.index}`, callback_data: `pick_photo:${i}` }
          ]]
        }
      );
    }

    await tg.sendMessage(chatId, 'Tap a button under any preview above to replace that image.', {
      reply_markup: { inline_keyboard: [[{ text: 'Back to Menu', callback_data: 'menu:main' }]] }
    });
    return;
  }

  if (data.startsWith('pick_photo:')) {
    const idx = Number(data.split(':')[1]);
    const photo = session.photos[idx];
    if (!photo) return;

    session.awaiting = { type: 'photo', target: photo.entryName };
    await saveSession(env, chatId, session);

    await tg.sendMessage(
      chatId,
      `Send the new photo now to replace <b>Photo ${photo.index}</b> (<code>${escapeHtml(photo.entryName)}</code>).`,
      { reply_markup: { inline_keyboard: [[{ text: 'Cancel', callback_data: 'menu:main' }]] } }
    );
    return;
  }

  if (data === 'menu:font') {
    const buttons = session.layers.map((layer) => [{
      text: `${layer.id + 1}. ${truncateLabel(getLayerDisplayText(session, layer))}`,
      callback_data: `font_layer:${layer.id}`
    }]);
    buttons.push([{ text: 'Back to Menu', callback_data: 'menu:main' }]);

    await tg.editMessageText(chatId, messageId, '<b>Select a text layer to change its font:</b>', {
      reply_markup: { inline_keyboard: buttons }
    });
    return;
  }

  if (data.startsWith('font_layer:')) {
    const layerId = Number(data.split(':')[1]);
    const buttons = FONT_CATALOG.map((f) => [{
      text: f.label,
      callback_data: `set_font:${layerId}:${f.id}`
    }]);
    buttons.push([{ text: 'Back', callback_data: 'menu:font' }]);

    await tg.editMessageText(
      chatId,
      messageId,
      `<b>Choose a font for Layer #${layerId + 1}:</b>`,
      { reply_markup: { inline_keyboard: buttons } }
    );
    return;
  }

  if (data.startsWith('set_font:')) {
    const [, layerIdStr, fontId] = data.split(':');
    const font = getFontById(fontId);
    if (!font) return;

    session.pendingFontEdits[layerIdStr] = font.id;
    await saveSession(env, chatId, session);

    await tg.editMessageText(
      chatId,
      messageId,
      `Queued font <b>${escapeHtml(font.label)}</b> for Layer #${Number(layerIdStr) + 1}.\n\n${buildSummaryText(session)}`,
      { reply_markup: buildMainMenuKeyboard(session) }
    );
    return;
  }

  if (data === 'bulk:confirm') {
    if (!session.draftBulk) return;
    applyDraftBulkToSession(session);
    session.draftBulk = null;
    session.awaiting = null;
    await saveSession(env, chatId, session);

    await tg.editMessageText(
      chatId,
      messageId,
      `All edits queued!\n\n${buildSummaryText(session)}`,
      { reply_markup: buildMainMenuKeyboard(session) }
    );
    return;
  }

  if (data === 'bulk:confirm_export') {
    if (session.draftBulk) {
      applyDraftBulkToSession(session);
      session.draftBulk = null;
      session.awaiting = null;
      await saveSession(env, chatId, session);
    }
    await exportPlp(tg, env, chatId, session);
    return;
  }

  if (data === 'bulk:edit_ar') {
    session.awaiting = { type: 'arabic_override' };
    await saveSession(env, chatId, session);
    await tg.sendMessage(chatId, 'Send the exact Arabic name you want to use:');
    return;
  }

  if (data === 'action:export') {
    await exportPlp(tg, env, chatId, session);
  }
}

function looksLikeKeyValueInput(text) {
  return /^(name|dob|date|birth|arabic|ar|title|l\d+)\s*[:=]/im.test(text);
}

async function handleKeyValueInput(tg, env, chatId, session, text) {
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const kvMap = {};
  for (const line of lines) {
    const idx = line.indexOf(':');
    if (idx === -1) continue;
    const rawKey = line.slice(0, idx).trim().toUpperCase().replace(/\s+/g, '_');
    const val = line.slice(idx + 1).trim();
    if (rawKey && val) kvMap[rawKey] = val;
  }

  const draft = {
    name_en: kvMap.NAME || kvMap.NAME_EN || kvMap.ENGLISH_NAME || null,
    dob: kvMap.DOB || kvMap.DATE || kvMap.DATE_OF_BIRTH || kvMap.BIRTH || null,
    name_ar: kvMap.ARABIC || kvMap.NAME_AR || kvMap.AR || null,
    extraEdits: {}
  };

  // Auto-transliterate English Name -> Arabic if Arabic was not provided manually
  if (draft.name_en && !draft.name_ar && (session.autoDetected?.name_ar || hasPlaceholder(session, 'NAME_AR'))) {
    draft.name_ar = await englishNameToArabic(draft.name_en);
  }

  // Handle generic {PLACEHOLDER} tags or direct L1/L2 layer numbers
  for (const [key, val] of Object.entries(kvMap)) {
    const directLayer = key.match(/^L(\d+)$/);
    if (directLayer) {
      const idx = Number(directLayer[1]) - 1;
      if (session.layers[idx]) {
        draft.extraEdits[idx] = session.bijoyMode ? unicodeToBijoy(val) : val;
      }
      continue;
    }

    const token = `{${key}}`;
    for (const layer of session.layers) {
      if (layer.text.includes(token)) {
        const current = draft.extraEdits[layer.id] ?? getLayerDisplayText(session, layer);
        const replaced = current.split(token).join(session.bijoyMode ? unicodeToBijoy(val) : val);
        draft.extraEdits[layer.id] = replaced;
      }
    }

    // Paired multilingual placeholder auto-fill (e.g. {TITLE_EN} -> {TITLE_BN}/{TITLE_HI}/{TITLE_AR})
    if (key.endsWith('_EN')) {
      const base = key.slice(0, -3);
      const langs = [
        { suffix: '_AR', code: 'ar' },
        { suffix: '_BN', code: 'bn' },
        { suffix: '_HI', code: 'hi' }
      ];
      for (const lang of langs) {
        const pairedKey = `${base}${lang.suffix}`;
        if (!kvMap[pairedKey] && hasPlaceholder(session, pairedKey)) {
          const translated = await translateText(val, 'en', lang.code);
          const pToken = `{${pairedKey}}`;
          for (const layer of session.layers) {
            if (layer.text.includes(pToken)) {
              const finalT = lang.code === 'bn' && session.bijoyMode ? unicodeToBijoy(translated) : translated;
              draft.extraEdits[layer.id] = layer.text.split(pToken).join(finalT);
            }
          }
        }
      }
    }
  }

  session.draftBulk = draft;
  session.awaiting = null;
  await saveSession(env, chatId, session);
  await sendBulkPreview(tg, chatId, session);
}

function hasPlaceholder(session, keyUpper) {
  const token = `{${keyUpper}}`;
  return session.layers.some((l) => l.text.includes(token));
}

async function sendBulkPreview(tg, chatId, session) {
  const d = session.draftBulk || {};
  const previewLines = ['<b>Preview Before Applying:</b>'];

  if (d.name_en) previewLines.push(`- English Name: <code>${escapeHtml(d.name_en)}</code>`);
  if (d.dob) previewLines.push(`- Date of Birth: <code>${escapeHtml(d.dob)}</code>`);
  if (d.name_ar) previewLines.push(`- Arabic Name (Auto): <code>${escapeHtml(d.name_ar)}</code>`);

  const extraCount = Object.keys(d.extraEdits || {}).length;
  if (extraCount > 0) {
    previewLines.push(`- Other matched layers: <b>${extraCount}</b>`);
  }

  if (previewLines.length === 1) {
    await tg.sendMessage(chatId, 'No matching fields found. Send lines like:\n<pre>Name: Rahim Ahmed\nDOB: 15/08/2003</pre>');
    return;
  }

  await tg.sendMessage(chatId, previewLines.join('\n'), {
    reply_markup: {
      inline_keyboard: [
        [{ text: 'Confirm & Export PLP Now', callback_data: 'bulk:confirm_export' }],
        [
          { text: 'Confirm (Edit More)', callback_data: 'bulk:confirm' },
          { text: 'Fix Arabic Name', callback_data: 'bulk:edit_ar' }
        ],
        [{ text: 'Cancel', callback_data: 'menu:main' }]
      ]
    }
  });
}

function applyDraftBulkToSession(session) {
  const d = session.draftBulk;
  if (!d) return;
  const ad = session.autoDetected || {};

  if (d.name_en && ad.name_en) {
    session.pendingTextEdits[ad.name_en.layerId] = `${ad.name_en.prefix}${d.name_en}`;
  }
  if (d.dob && ad.dob) {
    session.pendingTextEdits[ad.dob.layerId] = `${ad.dob.prefix}${d.dob}`;
  }
  if (d.name_ar && ad.name_ar) {
    session.pendingTextEdits[ad.name_ar.layerId] = `${ad.name_ar.prefix}${d.name_ar}`;
  }
  for (const [layerId, val] of Object.entries(d.extraEdits || {})) {
    session.pendingTextEdits[layerId] = val;
  }
}

async function exportPlp(tg, env, chatId, session) {
  await tg.sendMessage(chatId, 'Building your edited <code>.plp</code> file...');
  try {
    // 1. Download original .plp
    const plpBytes = await tg.downloadFileBytes(session.plpFileId);

    // 2. Download any replacement photos in parallel
    const photoBytesMap = {};
    const photoEntries = Object.entries(session.pendingPhotoEdits || {});
    await Promise.all(
      photoEntries.map(async ([entryName, fileId]) => {
        photoBytesMap[entryName] = await tg.downloadFileBytes(fileId);
      })
    );

    // 3. Download any selected custom fonts in parallel
    const fontBytesMap = {};
    const fontEntries = Object.entries(session.pendingFontEdits || {});
    await Promise.all(
      fontEntries.map(async ([layerId, fontId]) => {
        const font = getFontById(fontId);
        if (!font) return;
        const bytes = await fetchFontBytes(env, font);
        fontBytesMap[layerId] = { fileName: font.fileName, bytes };
      })
    );

    // 4. Apply all edits in one pass and re-pack at level 0
    const outBytes = applyEditsAndRepack(plpBytes, session, photoBytesMap, fontBytesMap);

    const baseName = session.plpFileName.replace(/\.plp$/i, '');
    const outName = `${baseName}_edited.plp`;

    await tg.sendDocumentBytes(chatId, outBytes, outName, 'Here is your edited PixelLab file.');
  } catch (err) {
    await tg.sendMessage(
      chatId,
      `Export failed: <code>${escapeHtml(err.message)}</code>`
    );
  }
}
