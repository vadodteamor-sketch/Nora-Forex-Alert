# Nora Market Alert

Alert-only market scanner using Twelve Data and Telegram.

## Markets monitored
- EUR/USD — 15-minute candles
- XAU/USD — 30-minute candles
- BTC/USD — 15-minute candles
- BTC/USD — 1-hour candles

## Strategy
- EMA 20 / EMA 50 crossover
- RSI 14 confirmation
- ATR 14 for estimated stop-loss and take-profit levels
- Trend pullback and trend breakout confirmation
- Uses closed candles only
- Sends Telegram alerts only; it does not place trades

## Scan frequency
The scanner checks all four market/timeframe combinations approximately every 15 minutes. This reduces Twelve Data API usage to roughly 384 time-series requests per day, excluding retries.

## Required environment variables
Set these privately in Render:
- `TWELVE_DATA_API_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

Do not put API keys or bot tokens in GitHub files or chat messages.

## Deployment and state limitations
The current deployment is a Render Free Web Service, not a Background Worker. Free web services can spin down after inactivity. The signal tracker writes an atomic local JSON state file, but Render's free filesystem is ephemeral; signal numbers and open-signal history are not guaranteed to survive a restart or redeploy. Durable history requires a persistent storage service or database.

## Important
This is an experimental alert system, not a validated trading strategy. Market-data availability and API credits depend on the Twelve Data account and plan. Check the current plan limits before running. Signals and risk levels are estimates, not guarantees.
