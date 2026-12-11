import os
import time
import logging
import requests
import yfinance as yf
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nora")

SYMBOL = os.getenv("SYMBOL", "EURUSD=X")
INTERVAL = os.getenv("INTERVAL", "5m")
PERIOD = os.getenv("PERIOD", "5d")
CHECK_SECONDS = int(os.getenv("CHECK_SECONDS", "300"))
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

def telegram(message: str) -> None:
    if not TOKEN or not CHAT_ID:
        log.warning("Telegram is not configured; signal will only appear in service logs.")
        log.info("%s", message)
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    response = requests.post(url, json={"chat_id": CHAT_ID, "text": message}, timeout=20)
    response.raise_for_status()

def get_signal():
    data = yf.download(SYMBOL, period=PERIOD, interval=INTERVAL, progress=False, auto_adjust=False)
    if data is None or data.empty or len(data) < 60:
        log.warning("Not enough market data returned.")
        return None

    close = data["Close"]
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    close = close.dropna()
    if len(close) < 60:
        return None

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, pd.NA)
    rsi = 100 - (100 / (1 + rs))

    previous_up = ema20.iloc[-2] <= ema50.iloc[-2]
    current_up = ema20.iloc[-1] > ema50.iloc[-1]
    previous_down = ema20.iloc[-2] >= ema50.iloc[-2]
    current_down = ema20.iloc[-1] < ema50.iloc[-1]
    last_price = float(close.iloc[-1])
    last_rsi = float(rsi.iloc[-1]) if pd.notna(rsi.iloc[-1]) else 50.0

    if previous_up and current_up and 50 <= last_rsi <= 70:
        return ("BUY", last_price, last_rsi)
    if previous_down and current_down and 30 <= last_rsi <= 50:
        return ("SELL", last_price, last_rsi)
    return None

def main():
    log.info("Nora Forex Alert started for %s (%s). Alert-only; no trades are placed.", SYMBOL, INTERVAL)
    last_alert_key = None
    while True:
        try:
            signal = get_signal()
            if signal:
                direction, price, rsi = signal
                # Avoid repeating the same direction/price alert on every polling cycle.
                key = (direction, round(price, 5))
                if key != last_alert_key:
                    msg = (
                        f"Nora Forex Alert\n"
                        f"Pair: {SYMBOL}\n"
                        f"Timeframe: {INTERVAL}\n"
                        f"Signal: {direction}\n"
                        f"Latest price: {price:.5f}\n"
                        f"RSI(14): {rsi:.1f}\n\n"
                        "Educational alert only. Not financial advice. Confirm independently."
                    )
                    telegram(msg)
                    last_alert_key = key
            else:
                log.info("No signal.")
        except Exception:
            log.exception("Cycle failed.")
        time.sleep(CHECK_SECONDS)

if __name__ == "__main__":
    main()
