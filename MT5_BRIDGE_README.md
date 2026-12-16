# Nora MT5 Bridge (demo-first)

This adds an authenticated webhook bridge between the Nora scanner and one MT5 terminal.

## Safety defaults
- The MT5 Expert Advisor has `EnableTrading=false` by default. It only reports a dry-run until explicitly enabled in MT5.
- Start on the The True Trade demo account only.
- No MT5 login, investor password, broker password, or API secret belongs in GitHub or Telegram.
- Risk is calculated from equity and the signal stop-loss; default risk is 0.25% and the EA volume cap is 0.10 lots.
- The bridge queue is in memory. A Render restart clears queued signals. Do not treat this prototype as production-grade or use it for a live account.
- Run one EA instance only. Add the bridge HTTPS hostname to MT5: Tools > Options > Expert Advisors > Allow WebRequest for listed URL.

## Files
- `bridge_service.py`: small authenticated HTTP queue service.
- `mt5/NoraBridgeEA.mq5`: MT5 Expert Advisor. Attach to one chart; it polls the bridge.
- `main.py`: sends newly delivered Nora alerts to the bridge when both bridge environment variables are configured.

## Deployment outline
1. Create a separate Render **Free Web Service** from this repository, branch `feature/mt5-demo-bridge`, build command `pip install -r requirements.txt`, start command `python bridge_service.py`, health path `/healthz`.
2. Set `BRIDGE_API_TOKEN` to a long random secret in the bridge service.
3. On the existing Nora scanner service, set `BRIDGE_URL` to the new service URL and `BRIDGE_API_TOKEN` to the same secret. Keep all existing environment variables; do not replace them.
4. Compile `mt5/NoraBridgeEA.mq5` in MetaEditor on Windows. The Android MT5 app cannot run Expert Advisors.
5. In MT5 WebRequest allowlist, add the bridge HTTPS URL. Keep `EnableTrading=false` for connectivity testing.
6. Only after successful dry-run tests on the demo account, deliberately set `EnableTrading=true` on the EA attached to the demo account.

## Signal contract
The scanner posts a stable signal ID, symbol, timeframe, direction, entry, stop loss and take profit to `POST /signal`. The EA claims signals at `GET /next` and reports an execution/dry-run result to `POST /result`. All endpoints except `/healthz` require `Authorization: Bearer <BRIDGE_API_TOKEN>`.

This is a prototype, not a guarantee of fills. Market price can move between signal and execution; broker symbol names, minimum stop distances, volume steps, trading permissions, and slippage can reject orders. The EA rejects a signal if price has already moved beyond its SL/TP geometry.
