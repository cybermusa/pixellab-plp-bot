# PixelLab (.plp) Telegram Bot on Cloudflare Workers (Zero-AI, 100% Free)

A lightweight, production-ready Telegram Bot to edit PixelLab (`.plp`) files on Cloudflare Workers Free Tier + Cloudflare KV, with zero AI/LLM APIs.

## Features
- **Zero-Binary KV State:** Stores only Telegram `file_id`s and small JSON edits in KV; applies all changes in one pass on Export.
- **Fast Store-Mode Re-packing (`level: 0`):** Uses `fflate` with `level: 0` so 1-2 MB `.plp` files re-pack well within Cloudflare Workers' 10ms CPU limit.
- **Smart Auto-Detection:** Automatically finds English Name, Date of Birth (including typos like `Date f Birth`), and Arabic Name (`الاسم`), supporting both single-layer (`Name: Musa Talukder`) and split adjacent layers (`Name:` + `Musa Talukder`).
- **Auto Arabic Transliteration (No AI):** Send just `Name:` and `DOB:`, and the bot auto-fills the Arabic name via a free public translation endpoint with a quick preview before export.
- **Edit Text + Bijoy Toggle:** Preserves all original styles (font, size, color, shadow, stroke, position, RTL) and includes a pure-JS Bengali Unicode-to-Bijoy converter.
- **Replace Photo:** Sends previews of embedded images with numbered buttons (`Photo 1`, `Photo 2`, etc.).
- **Change Font:** Embeds `.ttf`/`.otf` fonts from GitHub raw URLs or KV and updates the layer font reference.

## Quick Edit Input Format (In Telegram)
After uploading a `.plp` file, send:
```text
Name: Rahim Ahmed
DOB: 15/08/2003
```
Optional 3rd line if you want to override the auto-generated Arabic name:
```text
Name: Rahim Ahmed
DOB: 15/08/2003
Arabic: رحيم أحمد
```

## Setup & Deployment (Wrangler)

### 1. Install dependencies
```bash
npm install
```

### 2. Login to Cloudflare
```bash
npx wrangler login
```

### 3. Create KV Namespace
```bash
npx wrangler kv namespace create PLP_SESSIONS
```
Copy the returned `id` and paste it into `wrangler.toml` under `[[kv_namespaces]]`.

### 4. Set your Telegram Bot Token (from @BotFather)
```bash
npx wrangler secret put TELEGRAM_BOT_TOKEN
```
Also update `WEBHOOK_SECRET` in `wrangler.toml` to a random secret string.

### 5. Deploy to Cloudflare Workers
```bash
npm run deploy
```
Copy your deployed Worker URL (for example: `https://pixellab-plp-telegram-bot.<your-subdomain>.workers.dev`).

### 6. Set the Telegram Webhook
Run this command in your terminal (replace `<BOT_TOKEN>`, `<WORKER_URL>`, and `<WEBHOOK_SECRET>`):
```bash
curl -X POST "https://api.telegram.org/bot<BOT_TOKEN>/setWebhook" \
  -H "Content-Type: application/json" \
  -d '{
    "url": "<WORKER_URL>",
    "secret_token": "<WEBHOOK_SECRET>"
  }'
```

### 7. Customizing Fonts
Edit `src/fonts.js` to add GitHub raw URLs for your favorite Bengali, Arabic, or English `.ttf`/`.otf` fonts.
