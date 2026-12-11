

import os
import time
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
import pandas as pd
import yfinance as yf

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("nora")

SYMBOL = os.getenv("SYMBOL", "EURUSD=X")
INTERVAL = "5m"
SLEEP_SECONDS = 60
last_alert = None


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Nora Forex Alert is running")

    def log_message(self, format, *args):
        return


def start_web_server():
    port = int(os.environ.get("PORT", "10000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
    log.info("Web server listening on port %s", port)
    server.serve_forever()


def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(
        alpha=1 / period, adjust=False
    ).mean()
    loss = (-delta.clip(upper=0)).ewm(
        alpha=1 / period, adjust=False
    ).mean()
    rs = gain / loss.replace(0, float("nan"))
    return 100 - (100 / (1 + rs))


def send_telegram(message):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        raise RuntimeError("Telegram credentials are missing in Render")

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    response = requests.post(
        url,
        json={"chat_id": chat_id, "text": message},
        timeout=20
    )
    response.raise_for_status()


def get_signal():
    data = yf.download(
        SYMBOL,
        period="5d",
        interval=INTERVAL,
        progress=False,
        auto_adjust=False,
        threads=False
    )

    if data.empty:
        raise RuntimeError("No market data returned")

    close = data["Close"]
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]

    frame = pd.DataFrame({"close": close}).dropna()
    frame["ema20"] = frame["close"].ewm(
        span=20, adjust=False
    ).mean()
    frame["ema50"] = frame["close"].ewm(
        span=50, adjust=False
    ).mean()
    frame["rsi14"] = rsi(frame["close"])
    frame = frame.dropna()

    if len(frame) < 3:
        return None, None

    # Ignore the newest candle while it is still forming.
    previous = frame.iloc[-3]
    current = frame.iloc[-2]

    if (
        previous["ema20"] <= previous["ema50"]
        and current["ema20"] > current["ema50"]
        and 50 <= current["rsi14"] <= 68
    ):
        return "BUY", current

    if (
        previous["ema20"] >= previous["ema50"]
        and current["ema20"] < current["ema50"]
        and 32 <= current["rsi14"] <= 50
    ):
        return "SELL", current

    return None, current


def bot_loop():
    global last_alert

    log.info("Nora started: %s, 5-minute alerts only", SYMBOL)

    while True:
        try:
            signal, candle = get_signal()

            if signal and candle is not None:
                stamp = str(candle.name)

                if stamp != last_alert:
                    message = (
                        f"Nora Forex Alert: {signal}\n"
                        f"Pair: EUR/USD\n"
                        f"Timeframe: 5m\n"
                        f"Price: {float(candle['close']):.5f}\n"
                        f"RSI(14): {float(candle['rsi14']):.1f}\n"
                        "EMA20/EMA50 crossover\n"
                        "Alert only — no trades are executed."
                    )
                    send_telegram(message)
                    log.info("Sent %s alert", signal)
                    last_alert = stamp

        except Exception:
            log.exception("Scan failed; retrying")

        time.sleep(SLEEP_SECONDS)


if __name__ == "__main__":
    threading.Thread(
        target=bot_loop,
        daemon=True
    ).start()

    start_web_server()
