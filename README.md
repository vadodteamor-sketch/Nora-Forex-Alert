# Nora Forex Alert

A simple **alert-only** Forex monitoring starter. It does not place trades or connect to a broker.

## Deploy on Render

1. Upload all files in this ZIP to the **root** of the GitHub repository (not inside another folder).
2. Confirm that `render.yaml` appears on the repository's main page beside `main.py` and `requirements.txt`.
3. In Render, create a new **Blueprint** from that repository. The Blueprint path should be `render.yaml`.
4. Review the service and its plan/cost before applying. This file uses Render's `starter` worker plan, which may incur charges. Do not deploy unless you accept the displayed price.

## Telegram setup

In Render's Environment settings, add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` as private environment variables. Never post your bot token publicly or send it in chat.

## Important limitations

Market data is fetched through Yahoo Finance (`yfinance`), which may be delayed, incomplete, or unavailable for some symbols/timeframes. The EMA/RSI signal rules are illustrative and have not been validated as a profitable strategy. Alerts are educational only, not financial advice. Test independently before relying on them.
