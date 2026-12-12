

import os
import time
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("nora")

API_KEY = os.getenv("TWELVE_DATA_API_KEY")
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

SYMBOL = "EUR/USD"
INTERVAL = "5min"
SLEEP_SECONDS = 60

last_alert = None


def send_telegram(message):
    if not BOT_TOKEN or not CHAT_ID:
        log.error("Telegram credentials are missing")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    try:
        response = requests.post(
            url,
            json={"chat_id": CHAT_ID, "text": message},
            timeout=20
        )
        response.raise_for_status()
        return True
    except Exception as e:
        log.error("Telegram error: %s", e)
        return False


def get_signal():
    if not API_KEY:
        raise RuntimeError("TWELVE_DATA_API_KEY is missing")

    response = requests.get(
        "https://api.twelvedata.com/time_series",
        params={
            "symbol": SYMBOL,
            "interval": INTERVAL,
            "outputsize": 100,
            "apikey": API_KEY
        },
        timeout=20
    )
    response.raise_for_status()

    data = response.json()

    if "values" not in data:
        raise RuntimeError(f"Market data error: {data}")

    df = pd.DataFrame(data["values"])
    df["close"] = pd.to_numeric(df["close"])
    df = df.iloc[::-1].reset_index(drop=True)

    if len(df) < 60:
        raise RuntimeError("Not enough market data")

    df["ema20"] = df["close"].ewm(
        span=20, adjust=False
    ).mean()

    df["ema50"] = df["close"].ewm(
        span=50, adjust=False
    ).mean()

    delta = df["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1/14, adjust=False, min_periods=14
    ).mean()

    avg_loss = loss.ewm(
        alpha=1/14, adjust=False, min_periods=14
    ).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))
    df["rsi"] = 100 - (100 / (1 + rs))

    previous = df.iloc[-2]
    current = df.iloc[-1]

    if pd.isna(current["rsi"]):
        return None

    if (
        previous["ema20"] <= previous["ema50"]
        and current["ema20"] > current["ema50"]
        and 50 < current["rsi"] < 70
    ):
        return "BUY", current

    if (
        previous["ema20"] >= previous["ema50"]
        and current["ema20"] < current["ema50"]
        and 30 < current["rsi"] < 50
    ):
        return "SELL", current

    return None


def bot_loop():
    global last_alert

    log.info("Nora Forex Alert started")

    while True:
        try:
            result = get_signal()

            if result:
                direction, candle = result
                candle_time = str(candle["datetime"])
                alert_id = f"{direction}_{candle_time}"

                if alert_id != last_alert:
                    message = (
                        "NORA FOREX ALERT\n\n"
                        f"Pair: {SYMBOL}\n"
                        f"Signal: {direction}\n"
                        f"Timeframe: 5 Minutes\n"
                        f"Price: {candle['close']}\n"
                        f"RSI: {candle['rsi']:.2f}\n"
                        f"Time: {candle_time}\n\n"
                        "Signal only - No automatic trading."
                    )

                    if send_telegram(message):
                        last_alert = alert_id
                        log.info("Signal sent: %s", direction)

        except Exception:
            log.exception("Bot loop error")

        time.sleep(SLEEP_SECONDS)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Nora Forex Alert is running")

    def log_message(self, format, *args):
        return


def start_server():
    port = int(os.environ.get("PORT", 10000))
    server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
    log.info("Health server running on port %s", port)
    server.serve_forever()


if __name__ == "__main__":
    threading.Thread(
        target=start_server,
        daemon=True
    ).start()

    bot_loop()
