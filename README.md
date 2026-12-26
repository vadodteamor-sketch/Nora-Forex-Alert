# Nora Market Alert + MT4 Demo Connector

Nora is an experimental market scanner with Telegram alerts and an optional **demo-only MT4 execution path**. It is not a validated trading strategy and does not guarantee fills or profits.

## Active scanner configuration

- EUR/USD — 15-minute candles
- BTC/USD — 15-minute candles
- BTC/USD — 1-hour candles
- Scan cycle: approximately every 6 minutes
- Market data: Twelve Data
- Alerts and operational notices: Telegram
- Timezone shown in alerts: Asia/Tehran

The scanner uses closed candles and the current NORA V2 trend-pullback filters (EMA 20/50/200, ADX, RSI and ATR). Stop-loss and take-profit levels are estimates derived from ATR. Signal-level TP/SL follow-ups are candle-based estimates, **not broker fills or account P/L**.

## MT4 routing and safety

Only EUR/USD is routed to the MT4 connector by default. BTC/USD remains Telegram-only until its exact broker contract, minimum volume and tick-value behavior are verified in the user's terminal.

The allowlist is enforced twice:
- Scanner handoff: `MT4_ALLOWED_SYMBOLS` (default: `EUR/USD`)
- Durable queue endpoint: same allowlist (default: `EUR/USD`)

The canonical MT4 source is `mt4/Nora_MT4_Connector.mq4`. Its safety defaults are:
- `EnableTrading=false` — dry-run by default
- Demo account check is mandatory even if trading is enabled
- Risk per trade: 0.25% of equity
- Maximum lot: 0.10
- Maximum open positions for the EA magic number: 4
- Poll interval: 15 seconds
- Allowed symbol: EURUSD
- If the risk-sized volume is below the broker minimum, the EA rejects the trade. It never rounds the minimum lot upward to force an order.

The EA reports execution, rejection, dry-run and failure results to the scanner. Results are stored idempotently and Telegram notifications remain pending until delivery succeeds. The EA also retries an unacknowledged result on queue redelivery and checks account history before resubmitting an order.

**Do not enable trading on a live account.** The EA contains a demo-account hard stop, but the user should still keep the MT4 terminal connected to the IFC demo account only.

## Deployment architecture

- `Nora-Forex-Alert` runs `python main.py` on Render.
- `nora-mt5-bridge` runs `python bridge_service.py` and proxies authenticated MT4 requests to the scanner's durable queue endpoints.
- PostgreSQL stores scanner state and the MT4 order queue.
- GitHub Actions provides the independent scanner watchdog and Render keep-alive checks.

Required private environment variables:

Scanner:
- `TWELVE_DATA_API_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `DATABASE_URL`
- `BRIDGE_URL`
- `BRIDGE_API_TOKEN`

Bridge:
- `BRIDGE_API_TOKEN` (same value as scanner)
- `NORA_BACKEND_URL` (scanner base URL)

Optional scanner setting:
- `MT4_ALLOWED_SYMBOLS` (default `EUR/USD`; comma-separated if additional symbols are later verified)

Never commit or paste API keys, bot tokens, database URLs or MT4 account credentials into GitHub source.

## Database migration warning

The current Render Free PostgreSQL instance in this workspace is scheduled to expire on **2027-01-14**. The scanner and bridge queue depend on it. A replacement database must be provisioned and the existing `nora_signal_state` and `nora_mt5_queue` data migrated before that date. Merely changing `DATABASE_URL` would lose the existing signal history and queue state. This migration is not complete yet.

## Operational limitations

- Render Free services can sleep and do not provide a guaranteed 24/7 SLA. GitHub keep-alive and watchdog workflows reduce, but do not eliminate, downtime.
- The current Render database blocks external connections until its IP allowlist is configured; do not remove or expose that restriction broadly.
- Do not apply the legacy `render.yaml` or `render-db.yaml` blindly. They do not describe the current two-service deployment and may create duplicate resources.
- The EA source must be compiled in MetaEditor on Windows and tested on the IFC demo account. Android MT4/MT5 apps do not run Expert Advisors.
