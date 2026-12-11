
import os
import time
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nora")

API_KEY = os.getenv("TWELVE_DATA_API_KEY")
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
SYMBOL = os.getenv("SYMBOL", "EUR/USD").upper().strip()
if SYMBOL in ("EURUSD", "EURUSD=X"):
    SYMBOL = "EUR/USD"

last_alert = None


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Nora is running")

    def log_message(self, *args):
        pass


def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    return 100 - 100 / (1 + rs)


def send_telegram(message):
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Missing Telegram token or chat ID")
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    response = requests.post(
        url, json={"chat_id": CHAT_ID, "text": message}, timeout=20
    )
    response.raise_for_status()
    if not response.json().get("ok"):
        raise RuntimeError("Telegram rejected message")


def get_signal():
    if not API_KEY:
        raise RuntimeError("TWELVE_DATA_API_KEY is missing")

    response = requests.get(
        "https://api.twelvedata.com/time_series",
        params={
            "symbol": SYMBOL,
            "interval": "5min",
            "outputsize": 100,
            "timezone": "UTC",
            "apikey": API_KEY,
        },
        timeout=25,
    )
    response.raise_for_status()
    data = response.json()

    if "values" not in data:
        raise RuntimeError(data.get("message", "No market data"))

    df = pd.DataFrame(data["values"])
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True, errors="coerce")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.dropna(subset=["datetime", "close"])
    df = df.sort_values("datetime").set_index("datetime")

    df["ema20"] = df["close"].ewm(span=20, adjust=False).mean()
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["rsi"] = rsi(df["close"])
    df = df.dropna()

    if len(df) < 3:
        raise RuntimeError("Not enough candle data")

    previous = df.iloc[-3]
    current = df.iloc[-2]

    if previous.ema20 <= previous.ema50 and current.ema20 > current.ema50 and 50 <= current.rsi <= 68:
        return "BUY", current

    if previous.ema20 >= previous.ema50 and current.ema20 < current.ema50 and 32 <= current.rsi <= 50:
        return "SELL", current

    return None, current


def bot_loop():
    global last_alert
    log.info("Nora started for %s", SYMBOL)

    while True:
        try:
            signal, candle = get_signal()
            if signal:
                stamp = str(candle.name)
                if stamp != last_alert:
                    message = (
                        f"Nora Forex Alert: {signal}\n"
                        f"Pair: {SYMBOL}\n"
                        f"Timeframe: 5m\n"
                        f"Price: {candle.close:.5f}\n"
                        f"RSI: {candle.rsi:.1f}\n"
                        "Alert only — no trades."
                    )
                    send_telegram(message)
                    last_alert = stamp
                    log.info("Alert sent: %s", signal)
            else:
                log.info("Scan complete: no signal")
        except Exception as exc:
            log.error("Scan failed: %s", exc)

        time.sleep(300)


if __name__ == "__main__":
    threading.Thread(target=bot_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    ThreadingHTTPServer(("0.0.0.0", port), HealthHandler).serve_forever()import os
import time
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nora")

API_KEY = os.getenv("TWELVE_DATA_API_KEY")
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
SYMBOL = os.getenv("SYMBOL", "EUR/USD").upper().strip()
if SYMBOL in ("EURUSD", "EURUSD=X"):
    SYMBOL = "EUR/USD"

last_alert = None


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Nora is running")

    def log_message(self, *args):
        pass


def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    return 100 - 100 / (1 + rs)


def send_telegram(message):
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Missing Telegram token or chat ID")
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    response = requests.post(
        url, json={"chat_id": CHAT_ID, "text": message}, timeout=20
    )
    response.raise_for_status()
    if not response.json().get("ok"):
        raise RuntimeError("Telegram rejected message")


def get_signal():
    if not API_KEY:
        raise RuntimeError("TWELVE_DATA_API_KEY is missing")

    response = requests.get(
        "https://api.twelvedata.com/time_series",
        params={
            "symbol": SYMBOL,
            "interval": "5min",
            "outputsize": 100,
            "timezone": "UTC",
            "apikey": API_KEY,
        },
        timeout=25,
    )
    response.raise_for_status()
    data = response.json()

    if "values" not in data:
        raise RuntimeError(data.get("message", "No market data"))

    df = pd.DataFrame(data["values"])
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True, errors="coerce")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.dropna(subset=["datetime", "close"])
    df = df.sort_values("datetime").set_index("datetime")

    df["ema20"] = df["close"].ewm(span=20, adjust=False).mean()
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["rsi"] = rsi(df["close"])
    df = df.dropna()

    if len(df) < 3:
        raise RuntimeError("Not enough candle data")

    previous = df.iloc[-3]
    current = df.iloc[-2]

    if previous.ema20 <= previous.ema50 and current.ema20 > current.ema50 and 50 <= current.rsi <= 68:
        return "BUY", current

    if previous.ema20 >= previous.ema50 and current.ema20 < current.ema50 and 32 <= current.rsi <= 50:
        return "SELL", current

    return None, current


def bot_loop():
    global last_alert
    log.info("Nora started for %s", SYMBOL)

    while True:
        try:
            signal, candle = get_signal()
            if signal:
                stamp = str(candle.name)
                if stamp != last_alert:
                    message = (
                        f"Nora Forex Alert: {signal}\n"
                        f"Pair: {SYMBOL}\n"
                        f"Timeframe: 5m\n"
                        f"Price: {candle.close:.5f}\n"
                        f"RSI: {candle.rsi:.1f}\n"
                        "Alert only — no trades."
                    )
                    send_telegram(message)
                    last_alert = stamp
                    log.info("Alert sent: %s", signal)
            else:
                log.info("Scan complete: no signal")
        except Exception as exc:
            log.error("Scan failed: %s", exc)

        time.sleep(300)


if __name__ == "__main__":
    threading.Thread(target=bot_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    ThreadingHTTPServer(("0.0.0.0", port), HealthHandler).serve_forever()
