// Lightweight Telegram Bot API client for Cloudflare Workers (pure Web APIs)

export class TelegramClient {
  constructor(botToken) {
    this.token = botToken;
    this.apiBase = `https://api.telegram.org/bot${botToken}`;
    this.fileBase = `https://api.telegram.org/file/bot${botToken}`;
  }

  async call(method, payload) {
    const resp = await fetch(`${this.apiBase}/${method}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const data = await resp.json();
    if (!data.ok) {
      throw new Error(`Telegram ${method} failed: ${data.description || resp.status}`);
    }
    return data.result;
  }

  async sendMessage(chatId, text, extra = {}) {
    return this.call('sendMessage', {
      chat_id: chatId,
      text,
      parse_mode: 'HTML',
      ...extra
    });
  }

  async editMessageText(chatId, messageId, text, extra = {}) {
    try {
      return await this.call('editMessageText', {
        chat_id: chatId,
        message_id: messageId,
        text,
        parse_mode: 'HTML',
        ...extra
      });
    } catch {
      return this.sendMessage(chatId, text, extra);
    }
  }

  async answerCallbackQuery(callbackQueryId, text = '') {
    try {
      return await this.call('answerCallbackQuery', {
        callback_query_id: callbackQueryId,
        text
      });
    } catch {
      return null;
    }
  }

  async sendPhotoBytes(chatId, bytes, fileName, mime, caption = '', replyMarkup = null) {
    const form = new FormData();
    form.append('chat_id', String(chatId));
    form.append('photo', new Blob([bytes], { type: mime || 'image/png' }), fileName);
    if (caption) {
      form.append('caption', caption);
      form.append('parse_mode', 'HTML');
    }
    if (replyMarkup) {
      form.append('reply_markup', JSON.stringify(replyMarkup));
    }
    const resp = await fetch(`${this.apiBase}/sendPhoto`, {
      method: 'POST',
      body: form
    });
    const data = await resp.json();
    if (!data.ok) {
      throw new Error(`Telegram sendPhoto failed: ${data.description || resp.status}`);
    }
    return data.result;
  }

  async sendDocumentBytes(chatId, bytes, fileName, caption = '') {
    const form = new FormData();
    form.append('chat_id', String(chatId));
    form.append('document', new Blob([bytes], { type: 'application/octet-stream' }), fileName);
    if (caption) {
      form.append('caption', caption);
      form.append('parse_mode', 'HTML');
    }
    const resp = await fetch(`${this.apiBase}/sendDocument`, {
      method: 'POST',
      body: form
    });
    const data = await resp.json();
    if (!data.ok) {
      throw new Error(`Telegram sendDocument failed: ${data.description || resp.status}`);
    }
    return data.result;
  }

  async downloadFileBytes(fileId) {
    const fileInfo = await this.call('getFile', { file_id: fileId });
    const filePath = fileInfo.file_path;
    const resp = await fetch(`${this.fileBase}/${filePath}`);
    if (!resp.ok) {
      throw new Error(`Failed to download file ${filePath}: HTTP ${resp.status}`);
    }
    const buf = await resp.arrayBuffer();
    return new Uint8Array(buf);
  }
}

export function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}
