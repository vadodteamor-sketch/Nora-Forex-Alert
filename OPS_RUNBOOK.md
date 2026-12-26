# Nora operations and cutover checklist

## Current live topology (audited 2026-12-26)

- Scanner service: Render Free, Oregon, branch `main`, start command `python main.py`.
- MT4 bridge service: Render Free, Frankfurt, branch `feature/mt5-demo-bridge`, start command `python bridge_service.py`, health path `/healthz`.
- Scanner and bridge share `BRIDGE_API_TOKEN`; bridge calls scanner through `NORA_BACKEND_URL`.
- PostgreSQL: Render Free, Oregon; the scanner creates the state and queue tables.
- The scanner currently monitors EUR/USD 15m, BTC/USD 15m and BTC/USD 1h. Only EUR/USD is allowed to enter the MT4 queue by default after this hardening change.

## Important actions still requiring user-side access

1. **Database migration:** current Render Free PostgreSQL expires 2027-01-14. Provision the replacement database (Neon Free is one possible option), export both tables from Render, import them into the replacement, verify row counts and then change scanner `DATABASE_URL`. Do not switch the URL before copying the data. The current Render database IP allowlist is empty; a controlled temporary allowlist is required for an external export.
2. **MT4 source install:** compile `mt4/Nora_MT4_Connector.mq4` in MetaEditor. The former read-only source is preserved as `mt4/Nora_MT4_Connector_READONLY_BACKUP.mq4`. Keep `EnableTrading=false` for the first compile/connectivity test. Confirm the account is IFC demo, verify the displayed symbol is EURUSD, inspect broker min lot/tick size/tick value, and only then deliberately enable demo execution.
3. **Render branch alignment:** the bridge service still deploys from `feature/mt5-demo-bridge`. The integrated source now exists on `main`; after this PR is merged, the Render bridge service's branch can be switched to `main` in its settings. The running bridge code is unchanged by the scanner-only deploy, so this is not an emergency restart.

## Validation required before any demo execution

- GitHub CI: Python syntax compilation and unit tests.
- Render scanner: `/health` healthy and `/alerts` reports the three expected markets.
- Bridge: `/healthz` healthy; MT4 polling returns HTTP 200.
- MT4: dry-run result reaches Telegram.
- Demo execution: one EURUSD demo order opens with server-side SL/TP, and the result callback is recorded once.
- Retry test: temporarily interrupt result reporting, confirm the queue redelivers, and confirm the same signal does not open a second order.
- Risk test: if the minimum lot exceeds the 0.25% risk budget, the EA must reject it and report actual min-lot/tick-value diagnostics. Do not increase risk to force a fill.

No live trading is permitted.
