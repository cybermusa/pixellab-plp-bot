# PixelLab (.plp) Studio Telegram Bot (Render.com Free Tier, Zero-AI)

Full-featured PixelLab (`.plp`) editor bot running 100% free on Render.com (Python 3), with:
- Persistent Bottom Menu (`Open Menu`, `Quick Edit Guide`, `Bot ON`, `Bot OFF (Sleep)`) + Telegram Command Menu
- Interactive Control Panel to edit **all text layers**, replace **all embedded photos**, and embed custom `.ttf`/`.otf` fonts
- Smart Auto-Detection for English Name, Date of Birth, and Arabic Name
- Free non-AI English-to-Arabic transliteration with preview confirmation
- Dual Export: **Export PLP** (100% lossless `.plp`) and **Export PNG** (direct `.png` render)
- Manual ON/OFF controls + 10-minute automatic Sleep Mode

## Render.com Setup (via GitHub)
1. Upload all 6 files (`bot.py`, `plp_engine.py`, `fonts.py`, `bijoy.py`, `translate.py`, `requirements.txt`) to your GitHub repo root.
2. On Render.com Web Service:
   - **Runtime:** `Python 3`
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python bot.py`
   - **Instance Type:** `Free`
   - **Environment Variable:** `TELEGRAM_BOT_TOKEN` = your `@BotFather` token
3. Delete any previous webhook once by opening in your browser:
   `https://api.telegram.org/bot<BOT_TOKEN>/deleteWebhook`
4. Optional 24/7 keep-alive: Add your Render URL (`https://your-bot.onrender.com`) to [cron-job.org](https://cron-job.org) with a 10-minute GET ping.
