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
- Trend pullback and trend breakout confirmation
- Uses closed candles only
- Sends Telegram alerts only; it does not place trades

## Scan frequency
The scanner checks three market/timeframe combinations approximately every six minutes. This is roughly 720 time-series requests per day before retries, leaving a small buffer under an 800-credit/day free allowance. The EUR/USD 5-minute feed may be processed with a delay of up to one scan interval.

## Required environment variables
Set these privately in Render:
- `TWELVE_DATA_API_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

Do not put API keys or bot tokens in GitHub files or chat messages.

## Durable signal history (recommended)
The tracker supports PostgreSQL through the `DATABASE_URL` environment variable. When configured, signal numbers, duplicate-suppression keys, and open signals are stored in PostgreSQL. If PostgreSQL becomes unavailable, the scanner pauses rather than knowingly continuing without its durable state.

A no-cost option is a Neon Free PostgreSQL project. Its published Free allowance currently includes 100 CU-hours, 1 GB PostgreSQL storage, and 5 GB monthly egress per project; compute scales to zero after five idle minutes. Quota exhaustion can suspend database access until the next monthly reset. See [Neon Free plan limits](https://neon.com/docs/introduction/plans).

Setup:
1. Create a PostgreSQL project on [Neon](https://console.neon.tech/).
2. In the Neon dashboard, open **Connect** and copy the connection string for the main branch. Use the pooled connection string if Neon offers it.
3. In Render, open the Nora service → **Environment** → **Add Environment Variable**.
4. Set the key to `DATABASE_URL` and paste the connection string as its value. Never post this value in chat or commit it to GitHub.
5. Save changes and let Render redeploy. On startup, Nora creates its small state table automatically. Check logs for `Loaded durable PostgreSQL tracker`.

Until `DATABASE_URL` is configured and the logs confirm PostgreSQL is loaded, Nora uses the Render local JSON fallback. Render Free's filesystem is ephemeral, so that fallback is not durable.

## Important
This is an experimental alert system, not a validated trading strategy. Market-data availability and API credits depend on the Twelve Data account and plan. Check the current plan limits before running. Signals and risk levels are estimates, not guarantees.
