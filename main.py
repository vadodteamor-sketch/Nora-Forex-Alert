import os
import time
import requests
import pandas as pd
import yfinance as yf

SYMBOL = "EURUSD=X"
INTERVAL = "5m"
SLEEP_SECONDS = 60

def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False).mean()
    rs = gain / loss.replace(0, pd.NA)
    return 100 - (100 / (1 + rs))

def send_telegram(message):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram credentials are not configured; alert:", message)
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    response = requests.post(url, json={"chat_id": chat_id, "text": message}, timeout=20)
    response.raise_for_status()

def get_signal():
    data = yf.download(SYMBOL, period="5d", interval=INTERVAL, progress=False, auto_adjust=False)
    if data.empty:
        raise RuntimeError("No market data returned")
    close = data["Close"]
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    frame = pd.DataFrame({"close": close}).dropna()
    frame["ema20"] = frame["close"].ewm(span=20, adjust=False).mean()
    frame["ema50"] = frame["close"].ewm(span=50, adjust=False).mean()
    frame["rsi14"] = rsi(frame["close"])
    frame = frame.dropna()
    if len(frame) < 2:
        return None, None
    previous, current = frame.iloc[-2], frame.iloc[-1]
    if previous["ema20"] <= previous["ema50"] and current["ema20"] > current["ema50"] and current["rsi14"] < 70:
        return "BUY", current
    if previous["ema20"] >= previous["ema50"] and current["ema20"] < current["ema50"] and current["rsi14"] > 30:
        return "SELL", current
    return None, current

def main():
    print("Nora Forex Alert started. Alert-only mode; no trades are placed.")
    last_alert = None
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
                        "EMA20/EMA50 crossover"
                    )
                    send_telegram(message)
                    print(message)
                    last_alert = stamp
            time.sleep(SLEEP_SECONDS)
        except Exception as exc:
            print("Temporary error:", exc)
            time.sleep(SLEEP_SECONDS)

if __name__ == "__main__":
    main()
