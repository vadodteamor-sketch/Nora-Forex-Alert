# Nora Market Alert

Alert-only market scanner using Twelve Data and Telegram.

## Markets monitored
- EUR/USD — 5-minute candles
- BTC/USD — 15-minute candles
- BTC/USD — 1-hour candles

## Strategy
- EMA 20 / EMA 50 crossover
- RSI 14 confirmation
- ATR 14 for estimated stop-loss and take-profit levels
- Uses closed candles only
- Sends Telegram alerts only; it does not place trades

## Required environment variables
Set these privately in Render:
- `TWELVE_DATA_API_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

Do not put API keys or bot tokens in GitHub files or chat messages.

## Deploy
Render Background Worker is configured by `render.yaml`.

## Important
This is an experimental alert system, not a validated trading strategy. Market-data availability and API credits depend on the Twelve Data account and plan. Check the current plan limits before running. Signals and risk levels are estimates, not guarantees.
