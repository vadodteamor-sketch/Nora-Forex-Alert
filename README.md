# Nora Forex Alert

A simple EUR/USD 5-minute alert-only bot.

## Strategy
- EMA 20 and EMA 50 crossover
- RSI 14 confirmation
- Sends Telegram alerts only; it does not place trades.

## Required environment variables
Set these privately in Render:
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

## Deploy
Create a Render Background Worker from this repository using `render.yaml`.

## Important
This is an experimental example, not a validated trading strategy. Yahoo Finance data may be delayed, incomplete, or unavailable. Alerts are not financial advice. Check the service price before deploying; the configured `starter` worker may incur charges. 
.

