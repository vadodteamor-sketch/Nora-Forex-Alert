# Nora MT4 demo connector

Compile `mt4/Nora_MT4_Connector.mq4` in MetaEditor and attach one instance to the EURUSD chart.

- Default `EnableTrading=false`: connection and dry-run only.
- Hard account gate: `IsDemo()` must be true before any order can be sent.
- `AllowedSymbols=EURUSD` by default; server-side routing also blocks other symbols.
- `RiskPercent=0.25`; lot size is rounded down to the broker's volume step.
- If the risk-sized lot is below broker minimum, the EA rejects the order and reports risk budget, raw lots, minimum lot, lot step, tick value and tick size. It never raises volume to the minimum.
- `MaxLot=0.10`; `MaxOpenPositions=4`; polling defaults to 15 seconds.
- Result callbacks are retried when the durable queue redelivers a signal. Existing open and historical orders are checked by magic number and signal ID to prevent duplicate execution.

Add `https://nora-mt5-bridge.onrender.com` to MT4's WebRequest allowlist.

The read-only source that was previously at `Nora_MT4_Connector.mq4` is preserved in `Nora_MT4_Connector_READONLY_BACKUP.mq4`. Do not enable the EA on a live account. The source must still be compiled and tested on the IFC demo terminal before it can be considered verified.
