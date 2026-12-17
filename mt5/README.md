# Nora MT5 Demo AutoTrader

This Expert Advisor is an experimental execution client for Nora's PostgreSQL-backed MT5 queue.

## Safety defaults

- Refuses to initialize unless the connected account is a MetaTrader DEMO account.
- Maximum risk is 0.25% of equity per trade by default.
- Hard cap of 0.10 lots per order and no more than two simultaneous Nora positions.
- Daily loss stop is 1.0% of the balance captured at the start of the broker-server day.
- Refuses a trade if its risk-sized volume is below the broker's minimum; it does not round risk upward.
- Allows at most one open position per broker symbol.
- Rejects stale signals, unsupported symbols, invalid SL/TP placement, and excessive entry-price drift.
- Uses a persistent terminal Global Variable to prevent the same signal ID from being executed twice.
- Does not contain a token. Set the bridge token privately in the EA inputs.

## Important prerequisites

This EA requires the desktop MetaTrader 5 terminal and a Windows environment (a computer or compatible VPS). The Android MT5 app cannot run Expert Advisors.

The EA is not compiled or broker-tested in this repository. Do not attach it to a live account. It must first be compiled in MetaEditor and tested on the user's demo account.

## Setup for a demo terminal

1. Open MetaEditor from the desktop MT5 terminal.
2. Open mt5/Nora_Demo_AutoTrader.mq5 and compile it.
3. In MT5, open Tools → Options → Expert Advisors.
4. Add https://nora-mt5-bridge.onrender.com to the allowed WebRequest URLs.
5. Attach the EA to any chart on the demo account and enable Algo Trading.
6. In EA inputs, set the bridge token privately. Confirm the broker's exact Market Watch names for EUR/USD and BTC/USD and update the symbol inputs if needed.
7. Keep the account in DEMO mode. The EA refuses non-demo accounts.

## Backend gate

The Nora backend currently keeps automatic forwarding disabled by default. The MT5_AUTO_FORWARD environment variable must remain unset/false until the EA has been compiled, installed, and its demo-only protections reviewed. Do not enable it merely to test connectivity: an enabled forwarder can put queue items in reach of the EA.

## Current limitations

- No MetaEditor compiler or live broker terminal is available in this repository workflow, so successful compilation and order execution are not yet verified.
- Broker symbol names and contract specifications vary. In particular, BTC/USD may be named differently and may have different minimum volume, tick value, and stop-distance rules.
- Render Free services can sleep or restart; polling latency and order timing are not guaranteed.
- This is experimental software, not a validated profitable strategy. Continue demo testing and review execution logs before considering any real-money use.
