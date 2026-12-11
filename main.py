import os
import time
import logging
from datetime import datetime, timezone

import pandas as pd
import requests
import yfinance as yf

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("nora")

SYMBOL = "EURUSD=X"
INTERVAL = "5m"
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "60"))
ATR_SL_MULTIPLIER = float(os.getenv("ATR_SL_MULTIPLIER", "1.5"))
REWARD_RISK = float(os.getenv("REWARD_RISK", "1.5"))

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

last_alert_key = None


def telegram_send(message: str) -> None:
    if not BOT_TOKEN or not CHAT_ID:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in the service environment.")
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    response = requests.post(
        url,
        json={"chat_id": CHAT_ID, "text": message, "disable_web_page_preview": True},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API error: {payload}")


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ema20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["ema50"] = df["Close"].ewm(span=50, adjust=False).mean()

    delta = df["Close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, pd.NA)
    df["rsi14"] = 100 - (100 / (1 + rs))

    previous_close = df["Close"].shift(1)
    true_range = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - previous_close).abs(),
            (df["Low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    df["atr14"] = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    return df


def fetch_candles() -> pd.DataFrame:
    raw = yf.download(
        SYMBOL,
        period="5d",
        interval=INTERVAL,
        auto_adjust=False,
        progress=False,
        threads=False,
    )
    if raw is None or raw.empty:
        raise RuntimeError("Market data provider returned no candles.")
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    needed = ["Open", "High", "Low", "Close"]
    missing = [col for col in needed if col not in raw.columns]
    if missing:
        raise RuntimeError(f"Market data is missing columns: {missing}")
    raw = raw[needed].dropna()
    # Ignore the newest candle because it may still be forming.
    if len(raw) > 1:
        raw = raw.iloc[:-1]
    if len(raw) < 60:
        raise RuntimeError("Not enough candles to calculate indicators.")
    return add_indicators(raw)


def make_signal(df: pd.DataFrame):
    row = df.iloc[-1]
    if pd.isna(row["rsi14"]) or pd.isna(row["atr14"]):
        return None

    close = float(row["Close"])
    atr = float(row["atr14"])
    ema20 = float(row["ema20"])
    ema50 = float(row["ema50"])
    rsi = float(row["rsi14"])

    # Trend + momentum filter. This is a starter rule set, not a proven strategy.
    if ema20 > ema50 and 50 <= rsi <= 68:
        direction = "BUY"
        stop = close - ATR_SL_MULTIPLIER * atr
        target = close + REWARD_RISK * (close - stop)
    elif ema20 < ema50 and 32 <= rsi <= 50:
        direction = "SELL"
        stop = close + ATR_SL_MULTIPLIER * atr
        target = close - REWARD_RISK * (stop - close)
    else:
        return None

    candle_time = df.index[-1]
    if getattr(candle_time, "tzinfo", None) is None:
        candle_time = candle_time.tz_localize("UTC")
    else:
        candle_time = candle_time.tz_convert("UTC")

    return {
        "direction": direction,
        "entry": close,
        "stop": stop,
        "target": target,
        "rsi": rsi,
        "ema20": ema20,
        "ema50": ema50,
        "time": candle_time,
    }


def format_price(value: float) -> str:
    return f"{value:.5f}"


def scan_once():
    global last_alert_key
    candles = fetch_candles()
    signal = make_signal(candles)
    if not signal:
        log.info("No setup on the latest completed 5-minute candle.")
        return

    key = f'{signal["time"].isoformat()}-{signal["direction"]}'
    if key == last_alert_key:
        log.info("This candle's signal was already sent.")
        return

    emoji = "🟢" if signal["direction"] == "BUY" else "🔴"
    message = (
        f"{emoji} Nora Forex Alert — {signal['direction']} EUR/USD\n"
        f"Timeframe: M5\n"
        f"Entry: {format_price(signal['entry'])}\n"
        f"Stop Loss: {format_price(signal['stop'])}\n"
        f"Take Profit: {format_price(signal['target'])}\n"
        f"RSI(14): {signal['rsi']:.1f}\n"
        f"EMA20: {format_price(signal['ema20'])}\n"
        f"EMA50: {format_price(signal['ema50'])}\n"
        f"Candle (UTC): {signal['time'].strftime('%Y-%m-%d %H:%M')}\n\n"
        "Alert only — no trades are executed. Confirm spread and market conditions before acting."
    )
    telegram_send(message)
    last_alert_key = key
    log.info("Sent %s alert for candle %s", signal["direction"], signal["time"])


def main():
    log.info("Nora started: %s %s, alerts only.", SYMBOL, INTERVAL)
    while True:
        try:
            scan_once()
        except Exception:
            log.exception("Scan failed; will retry.")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
