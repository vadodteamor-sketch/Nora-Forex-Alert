# Nora Forex Alert

A **signal-only** EUR/USD alert worker for the 5-minute timeframe. It does not place trades and does not connect to a broker account.

## Strategy in this starter

- Market: EUR/USD (`EURUSD=X`, Yahoo Finance data)
- Timeframe: 5 minutes
- Indicators: EMA 20, EMA 50, RSI 14, ATR 14
- BUY filter: EMA20 above EMA50 and RSI between 50 and 68
- SELL filter: EMA20 below EMA50 and RSI between 32 and 50
- Stop loss: 1.5 × ATR from entry
- Take profit: 1.5R
- Only completed candles are evaluated; one alert maximum per direction per candle.

These are initial example rules, not a tested or profitable trading system. Market data from Yahoo Finance may be delayed, incomplete, or unavailable. Validate alerts against a broker-grade feed and paper-test before relying on them.

## Telegram setup

1. Create a Telegram bot with `@BotFather` and copy its token.
2. Start a chat with your bot and send `/start`.
3. Obtain your numeric chat ID (for example via a trusted Telegram getUpdates method).
4. Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` as private environment variables in Render.

**Never put the Telegram token in this repository or send it in chat.**

## Deploy on Render

1. Upload these project files to your GitHub repository.
2. In Render, choose **New → Blueprint** and connect the GitHub repository.
3. Render reads `render.yaml` and creates a background worker.
4. Add the two secret environment variables above in Render, then deploy.

A continuously running Render worker may require a paid plan. Check the current Render pricing before confirming any payment. Do not enable broker credentials or live trading; this project has no trade execution code.

## Run locally

```bash
python -m pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN="your-token"
export TELEGRAM_CHAT_ID="your-chat-id"
python main.py
```
