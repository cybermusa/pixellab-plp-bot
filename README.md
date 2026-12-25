# Direct PNG Template Telegram Bot (Zero-AI, 100% Free)

Generates ready-to-use high-resolution **PNG** images directly in Telegram from your blank PixelLab template (`assets/template.png`), with:
- Automatic English Name -> Arabic Name transliteration (no AI)
- Proper Arabic RTL letter joining (`arabic-reshaper` + `python-bidi`)
- Automatic photo center-cropping & rounded corners
- Built-in `/grid` command to visually find exact `(x, y)` pixel coordinates

## Folder Structure
Put your blank PixelLab PNG and `.ttf` fonts inside `assets/`:
```text
png-template-bot/
  bot.py
  renderer.py
  translate.py
  config.json
  requirements.txt
  assets/
    template.png            <-- Export blank template (no Name/DOB/Arabic/Photo) from PixelLab
    fonts/
      Roboto-Bold.ttf       <-- Your English font
      Cairo-Bold.ttf        <-- Your Arabic font
```

## Deploy 100% Free on Render.com (via GitHub)
1. Upload this project (including your `assets/template.png` and `.ttf` fonts) to a GitHub repo.
2. Go to https://render.com -> **New +** -> **Web Service** -> connect your GitHub repo.
3. Settings:
   - **Runtime:** Python 3
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python bot.py`
   - **Instance Type:** Free
4. Under **Environment Variables**, add:
   - Key: `TELEGRAM_BOT_TOKEN`
   - Value: your `@BotFather` token
5. Click **Create Web Service**.

## Run Locally / on Termux (Android)
```bash
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN="your_bot_token_here"
python bot.py
```

## How to Set Exact Coordinates (Takes 1 Minute)
1. Start the bot and send `/grid`.
2. The bot sends back `template_grid.png` with Red X lines, Blue Y lines, and a Green box for the photo.
3. Read the `(x, y)` coordinates where Name, DOB, Arabic Name, and Photo should appear.
4. Update `config.json` on GitHub and commit (Render auto-redeployes in 1 minute).

## Daily Usage in Telegram
Send a **Photo** with this 2-line caption:
```text
Name: Rahim Ahmed
DOB: 15/08/2003
```
Tap **Generate PNG Now** and the bot replies with your final full-quality `.png` file!
