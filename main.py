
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
            "outputsize": 150,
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
    df["high"] = pd.to_numeric(df["high"])
    df["low"] = pd.to_numeric(df["low"])
    df = df.iloc[::-1].reset_index(drop=True)

    # Ignore the newest candle because it may still be forming.
    df = df.iloc[:-1].copy()

    if len(df) < 60:
        raise RuntimeError("Not enough closed market candles")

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
        alpha=1 / 14, adjust=False, min_periods=14
    ).mean()
    avg_loss = loss.ewm(
        alpha=1 / 14, adjust=False, min_periods=14
    ).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))
    df["rsi"] = 100 - (100 / (1 + rs))

    previous = df.iloc[-2]
    current = df.iloc[-1]

    # ATR 14 for illustrative stop and target levels.
    previous_close = df["close"].shift(1)
    true_range = pd.concat([
        df["high"] - df["low"],
        (df["high"] - previous_close).abs(),
        (df["low"] - previous_close).abs()
    ], axis=1).max(axis=1)

    atr = true_range.ewm(
        alpha=1 / 14, adjust=False, min_periods=14
    ).mean().iloc[-1]

    if pd.isna(current["rsi"]) or pd.isna(atr) or atr <= 0:
        return None

    direction = None

    if (
        previous["ema20"] <= previous["ema50"]
        and current["ema20"] > current["ema50"]
        and 50 < current["rsi"] < 70
    ):
        direction = "BUY"

    elif (
        previous["ema20"] >= previous["ema50"]
        and current["ema20"] < current["ema50"]
        and 30 < current["rsi"] < 50
    ):
        direction = "SELL"

    if not direction:
        return None

    price = float(current["close"])
    stop_distance = 1.5 * float(atr)
    target_distance = 1.5 * stop_distance

    if direction == "BUY":
        stop_loss = price - stop_distance
        take_profit = price + target_distance
    else:
        stop_loss = price + stop_distance
        take_profit = price - target_distance

    return {
        "direction": direction,
        "time": str(current["datetime"]),
        "price": price,
        "rsi": float(current["rsi"]),
        "atr": float(atr),
        "stop_loss": stop_loss,
        "take_profit": take_profit
    }


def bot_loop():
    global last_alert
    log.info("Nora Forex Alert started")
    if send_telegram(
        "NORA FOREX ALERT\n\n"
        "Telegram connection test: SUCCESS.\n"
        "This is a test message, not a trading signal."
    ):
        log.info("Telegram startup test sent successfully")
    else:
        log.error("Telegram startup test failed")
    while True:
        try:
            signal = get_signal()

            if signal:
                alert_id = (
                    f"{signal['direction']}_{signal['time']}"
                )

                if alert_id != last_alert:
                    message = (
                        "NORA FOREX ALERT\n\n"
                        f"Pair: {SYMBOL}\n"
                        f"Signal: {signal['direction']}\n"
                        "Timeframe: 5 Minutes\n"
                        f"Price: {signal['price']:.5f}\n"
                        f"RSI: {signal['rsi']:.2f}\n"
                        f"ATR: {signal['atr']:.5f}\n"
                        f"Stop Loss: {signal['stop_loss']:.5f}\n"
                        f"Take Profit: {signal['take_profit']:.5f}\n"
                        f"Time: {signal['time']}\n\n"
                        "Risk note: Levels are estimates, not guarantees.\n"
                        "Maximum 2% account risk requires correct "
                        "position sizing.\n"
                        "Signal only - No automatic trading."
                    )

                    if send_telegram(message):
                        last_alert = alert_id
                        log.info("Signal sent: %s", signal["direction"])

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
    server = ThreadingHTTPServer(
        ("0.0.0.0", port), HealthHandler
    )
    log.info("Health server running on port %s", port)
    server.serve_forever()


if __name__ == "__main__":
    threading.Thread(
        target=start_server,
        daemon=True
    ).start()

    bot_loop()
