import os
import time
import logging
import threading
import io
import math
import struct
import wave
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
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

# Forex, gold, and Bitcoin streams.
MARKETS = [
    {"symbol": "EUR/USD", "interval": "15min", "label": "EUR/USD"},
    {"symbol": "BTC/USD", "interval": "15min", "label": "BTC/USD"},
    {"symbol": "BTC/USD", "interval": "1h", "label": "BTC/USD"},
]
# Three requests per cycle, approximately every six minutes: about 720/day.
# This leaves a small buffer under an 800-credit/day free API allowance.
POLL_SECONDS = 360
OUTPUT_SIZE = 250
last_alerts = {}
STATE_FILE = "nora_signal_state.json"
DATABASE_URL = os.getenv("DATABASE_URL")
signal_counter = 0
open_signals = []
outcome_history = []
state_storage_ready = False

# Runtime health state: distinguishes a live HTTP server from a live scanner.
last_scan_started_at = None
last_scan_completed_at = None
last_scan_errors = []
scan_cycle_count = 0
status_lock = threading.Lock()
mt5_notification_lock = threading.Lock()

def state_payload():
    return {
        "counter": signal_counter,
        "open_signals": open_signals,
        "outcome_history": outcome_history,
        "last_alerts": last_alerts,
    }

def load_signal_state():
    global signal_counter, open_signals, outcome_history, last_alerts, state_storage_ready
    if DATABASE_URL:
        try:
            import psycopg
            with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS nora_signal_state (
                        id SMALLINT PRIMARY KEY CHECK (id = 1),
                        payload JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)
                conn.execute("""
                    INSERT INTO nora_signal_state (id, payload)
                    VALUES (1, '{"counter":0,"open_signals":[],"last_alerts":{}}'::jsonb)
                    ON CONFLICT (id) DO NOTHING
                """)

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS nora_mt5_queue (
                        signal_id TEXT PRIMARY KEY,
                        payload JSONB NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending',
                        attempts INTEGER NOT NULL DEFAULT 0,
                        lease_until TIMESTAMPTZ,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        result JSONB
                    )
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS nora_mt5_queue_pending_idx
                    ON nora_mt5_queue (status, created_at)
                """)
                conn.execute("""
                    ALTER TABLE nora_mt5_queue
                    ADD COLUMN IF NOT EXISTS notification_pending BOOLEAN NOT NULL DEFAULT FALSE
                """)
                row = conn.execute(
                    "SELECT payload FROM nora_signal_state WHERE id = 1"
                ).fetchone()
            state = row[0] if row else {}
            signal_counter = int(state.get("counter", 0))
            open_signals = state.get("open_signals", [])
            outcome_history = state.get("outcome_history", [])
            last_alerts = state.get("last_alerts", {})
            state_storage_ready = True
            log.info("Loaded durable PostgreSQL tracker: counter=%s open=%s duplicate_keys=%s",
                     signal_counter, len(open_signals), len(last_alerts))
            return True
        except Exception:
            state_storage_ready = False
            log.exception("DURABLE_STATE_UNAVAILABLE: refusing to send signals until DATABASE_URL works")
            return False

    log.warning("DURABLE_STATE_NOT_CONFIGURED: using Render local filesystem; tracker can be lost on restart/redeploy")
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as state_file:
            state = json.load(state_file)
        signal_counter = int(state.get("counter", 0))
        open_signals = state.get("open_signals", [])
        last_alerts = state.get("last_alerts", {})
        log.info("Loaded local signal tracker: counter=%s open=%s duplicate_keys=%s",
                 signal_counter, len(open_signals), len(last_alerts))
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("Could not load local signal tracker state")
    state_storage_ready = True
    return True

def save_signal_state():
    if DATABASE_URL:
        try:
            import psycopg
            with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
                conn.execute("""
                    INSERT INTO nora_signal_state (id, payload, updated_at)
                    VALUES (1, %s::jsonb, NOW())
                    ON CONFLICT (id) DO UPDATE
                    SET payload = EXCLUDED.payload, updated_at = NOW()
                """, (json.dumps(state_payload(), ensure_ascii=False),))
            return True
        except Exception:
            log.exception("DURABLE_STATE_SAVE_FAILED: PostgreSQL tracker was not saved")
            return False

    # Atomic local fallback; this is not durable on Render Free.
    temp_file = STATE_FILE + ".tmp"
    try:
        with open(temp_file, "w", encoding="utf-8") as state_file:
            json.dump(state_payload(), state_file, ensure_ascii=False)
            state_file.flush()
            os.fsync(state_file.fileno())
        os.replace(temp_file, STATE_FILE)
        return True
    except Exception:
        log.exception("Could not save local signal tracker state")
        try:
            if os.path.exists(temp_file):
                os.remove(temp_file)
        except OSError:
            pass
        return False

def stable_signal_number(market, signal):
    market_codes = {
        ("EUR/USD", "15min"): "E15",
        ("BTC/USD", "15min"): "B15",
        ("BTC/USD", "1h"): "B1H",
    }
    candle_utc = datetime.strptime(
        signal["time"], "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=timezone.utc)
    stamp = candle_utc.strftime("%y%m%d%H%M")
    code = market_codes.get((market["symbol"], market["interval"]), "MKT")
    return f"{stamp}-{code}"


def register_signal(market, signal):
    global signal_counter
    number = stable_signal_number(market, signal)
    if any(item.get("number") == number for item in open_signals):
        log.warning("Signal registration skipped: #%s is already tracked", number)
        return None

    item = {
        "number": number,
        "symbol": market["symbol"],
        "label": market["label"],
        "interval": market["interval"],
        "direction": signal["direction"],
        "entry": signal["price"],
        "stop_loss": signal["stop_loss"],
        "take_profit": signal["take_profit"],
        "entry_candle": signal["time"],
        "last_checked": signal["time"],
    }
    signal_counter += 1
    open_signals.append(item)
    if not save_signal_state():
        open_signals.remove(item)
        signal_counter -= 1
        log.error("Signal #%s was NOT sent because durable registration failed", number)
        return None
    log.info("Signal #%s registered durably before Telegram delivery", number)
    return item

def check_signal_outcomes(market, df):
    global open_signals, outcome_history
    original_state = json.loads(json.dumps(open_signals))
    original_history = json.loads(json.dumps(outcome_history))
    remaining = []
    for item in open_signals:
        if item["symbol"] != market["symbol"] or item["interval"] != market["interval"]:
            remaining.append(item)
            continue
        outcome = None
        outcome_candle = None
        for _, candle in df.iterrows():
            candle_time = str(candle["datetime"])
            if candle_time <= item["last_checked"] or candle_time <= item["entry_candle"]:
                continue
            high = float(candle["high"])
            low = float(candle["low"])
            if item["direction"] == "BUY":
                hit_sl = low <= float(item["stop_loss"])
                hit_tp = high >= float(item["take_profit"])
            else:
                hit_sl = high >= float(item["stop_loss"])
                hit_tp = low <= float(item["take_profit"])
            if hit_sl and hit_tp:
                # OHLC data cannot reveal intrabar order; resolve conservatively.
                outcome = "STOP_LOSS"
                outcome_candle = candle_time
                log.warning(
                    "Signal #%s touched both TP and SL in one candle; conservatively recording STOP_LOSS | candle=%s",
                    item["number"], candle_time
                )
                break
            if hit_sl:
                outcome = "STOP_LOSS"
                outcome_candle = candle_time
                break
            if hit_tp:
                outcome = "TAKE_PROFIT"
                outcome_candle = candle_time
                break
            item["last_checked"] = candle_time
        if outcome:
            icon = "🎯" if outcome == "TAKE_PROFIT" else "🛑"
            outcome_utc = datetime.strptime(
                outcome_candle, "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=timezone.utc)
            outcome_tehran = outcome_utc.astimezone(
                ZoneInfo("Asia/Tehran")
            ).strftime("%Y-%m-%d %H:%M:%S")
            result = (
                "NORA SIGNAL RESULT\n\n"
                f"Signal number: #{item['number']}\n"
                f"Market: {item['label']}\n"
                f"Direction: {item['direction']}\n"
                f"Result: {outcome} {icon}\n"
                f"Entry: {float(item['entry']):.5f}\n"
                f"Stop Loss: {float(item['stop_loss']):.5f}\n"
                f"Take Profit: {float(item['take_profit']):.5f}\n"
                f"Result candle (Iran / Tehran): {outcome_tehran}\n"
                "Signal-level outcome from closed candles; not an MT4 fill or broker P/L."
            )
            if send_telegram(result):
                outcome_history.append({
                    "number": item["number"],
                    "symbol": item["symbol"],
                    "label": item["label"],
                    "interval": item["interval"],
                    "direction": item["direction"],
                    "entry": item["entry"],
                    "stop_loss": item["stop_loss"],
                    "take_profit": item["take_profit"],
                    "outcome": outcome,
                    "entry_candle": item["entry_candle"],
                    "result_candle": outcome_candle,
                })
                outcome_history = outcome_history[-1000:]
                log.info("Signal #%s closed: %s on candle %s", item["number"], outcome, outcome_candle)
            else:
                remaining.append(item)
        else:
            remaining.append(item)
    open_signals = remaining
    if not save_signal_state():
        open_signals = original_state
        outcome_history = original_history
        log.error("Outcome tracker save failed; restored in-memory open list and outcome history")


def _normalize_mt4_symbol(symbol):
    """Normalize feed and broker symbol spellings (for example BTC/USD and BTC USD)."""
    return str(symbol or "").strip().upper().replace("/", "").replace(" ", "").replace("-", "")


def mt4_allowed_symbols():
    """Symbols explicitly approved for the MT4 demo connector."""
    configured = os.getenv("MT4_ALLOWED_SYMBOLS", "EUR/USD")
    return {
        _normalize_mt4_symbol(item)
        for item in configured.split(",")
        if _normalize_mt4_symbol(item)
    }


def mt4_symbol_allowed(symbol):
    normalized = _normalize_mt4_symbol(symbol)
    return bool(normalized) and normalized in mt4_allowed_symbols()


def format_mt5_result_notification(signal_id, payload, result):
    status = str(result.get("status", "unknown")).lower()
    labels = {
        "executed": "DEMO ORDER OPENED",
        "placed": "ORDER ACCEPTED; FILL NOT CONFIRMED",
        "rejected": "ORDER REJECTED; NO TRADE",
        "failed": "ORDER FAILED; NO CONFIRMED TRADE",
        "dry_run": "DRY RUN; NO ORDER SENT",
    }
    return (
        "NORA MT4 DEMO EXECUTION\n\n"
        f"Signal: #{signal_id}\n"
        f"Market: {payload.get('symbol', 'unknown')}\n"
        f"Timeframe: {payload.get('timeframe', 'unknown')}\n"
        f"Status: {labels.get(status, status.upper())}\n"
        f"Details: {str(result.get('details', ''))[:350]}\n"
        "Demo account only. This notice is not a profit/loss statement."
    )


def notify_pending_mt5_results(limit=20):
    """Deliver persisted MT4 execution results to Telegram; retry until acknowledged."""
    if not DATABASE_URL or not BOT_TOKEN or not CHAT_ID:
        return 0
    try:
        import psycopg
        sent = 0
        with mt5_notification_lock:
            with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
                rows = conn.execute("""
                    SELECT signal_id, payload, result
                    FROM nora_mt5_queue
                    WHERE result IS NOT NULL AND notification_pending = TRUE
                    ORDER BY updated_at ASC
                    LIMIT %s
                """, (limit,)).fetchall()
            for signal_id, payload, result in rows:
                if not isinstance(payload, dict):
                    payload = json.loads(payload)
                if not isinstance(result, dict):
                    result = json.loads(result)
                message = format_mt5_result_notification(signal_id, payload, result)
                if not send_telegram(message):
                    log.error("MT4 result Telegram delivery failed; will retry | signal=%s", signal_id)
                    break
                with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
                    conn.execute("""
                        UPDATE nora_mt5_queue
                        SET notification_pending = FALSE
                        WHERE signal_id = %s AND notification_pending = TRUE
                    """, (signal_id,))
                sent += 1
                log.info("MT4 execution result notified on Telegram | signal=%s status=%s",
                         signal_id, result.get("status", "unknown"))
        return sent
    except Exception:
        log.exception("MT4 result notification worker failed; pending results will be retried")
        return 0


def forward_signal_to_mt5_bridge(tracked):
    """Queue only explicitly allowed symbols for the MT4 demo connector."""
    if os.getenv("MT4_SIGNAL_QUEUE_ENABLED", "true").strip().lower() not in ("1", "true", "yes", "on"):
        log.info("MT4 signal queue is disabled by configuration | signal #%s", tracked.get("number"))
        return False
    if not mt4_symbol_allowed(tracked.get("symbol")):
        log.info("MT4 route skipped: symbol is not in MT4_ALLOWED_SYMBOLS | signal #%s symbol=%s",
                 tracked.get("number"), tracked.get("symbol"))
        return False
    bridge_url = os.getenv("BRIDGE_URL", "").rstrip("/")
    bridge_token = os.getenv("BRIDGE_API_TOKEN", "")
    if not bridge_url or not bridge_token:
        log.warning("MT5 bridge is not configured; signal remains Telegram-only")
        return False
    try:
        candle_time = datetime.strptime(
            tracked["entry_candle"], "%Y-%m-%d %H:%M:%S"
        ).replace(tzinfo=timezone.utc)
        max_age = {"5min": 900, "15min": 2100, "1h": 7200}
        age_seconds = (datetime.now(timezone.utc) - candle_time).total_seconds()
        allowed_age = max_age.get(tracked["interval"])
        if allowed_age is None or age_seconds < -60 or age_seconds > allowed_age:
            log.info(
                "MT5 bridge retry skipped for #%s: signal is outside freshness window (age=%.0fs)",
                tracked["number"], age_seconds
            )
            return False
        payload = {
            "id": tracked["number"],
            "symbol": tracked["symbol"],
            "timeframe": tracked["interval"],
            "direction": tracked["direction"],
            "entry": tracked["entry"],
            "stop_loss": tracked["stop_loss"],
            "take_profit": tracked["take_profit"],
            # issued_at is handoff time; candle time remains the stable signal identity.
            # Freshness is checked above before enqueueing, while MT4 checks queue age from handoff.
            "issued_at": int(datetime.now(timezone.utc).timestamp()),
        }
        # The alert service and MT4 bridge run in different Render regions.
        # Free instances can take longer than the old 8-second timeout to wake.
        # The signal ID is the bridge queue primary key, so retrying is idempotent.
        last_error = None
        for attempt in range(1, 4):
            try:
                response = requests.post(
                    bridge_url + "/signal",
                    json=payload,
                    headers={"Authorization": "Bearer " + bridge_token},
                    timeout=(5, 25),
                )
                response.raise_for_status()
                try:
                    bridge_result = response.json()
                except ValueError:
                    bridge_result = {}
                log.info(
                    "Signal #%s accepted by durable MT4 queue | attempt=%s | duplicate=%s",
                    tracked["number"], attempt, bridge_result.get("duplicate", "unknown")
                )
                return True
            except requests.RequestException as exc:
                last_error = exc
                log.warning(
                    "MT4 bridge handoff attempt %s/3 failed for #%s: %s",
                    attempt, tracked["number"], exc
                )
                if attempt < 3:
                    time.sleep(attempt * 2)
        log.error(
            "MT4 bridge handoff failed after 3 attempts for #%s: %s",
            tracked["number"], last_error
        )
        return False
    except Exception as exc:
        log.error("MT4 bridge handoff preparation failed for #%s: %s", tracked.get("number"), exc)
        return False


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
    except Exception as exc:
        log.error("Telegram error: %s", exc)
        return False


def send_signal_sound():
    """Send a short original three-note Nora alert chime as an audio attachment."""
    if not BOT_TOKEN or not CHAT_ID:
        return False

    sample_rate = 16000
    notes = [(880, 0.18), (1175, 0.18), (1568, 0.34)]
    samples = bytearray()
    for frequency, duration in notes:
        count = int(sample_rate * duration)
        for i in range(count):
            fade = min(1.0, i / 180, (count - i) / 500)
            value = int(10500 * max(0.0, fade) * math.sin(
                2 * math.pi * frequency * i / sample_rate
            ))
            samples.extend(struct.pack("<h", value))

    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(samples))
    audio.seek(0)

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
    try:
        response = requests.post(
            url,
            data={"chat_id": CHAT_ID, "caption": "NORA ALERT SOUND"},
            files={"document": ("nora_alert.wav", audio, "audio/wav")},
            timeout=30,
        )
        response.raise_for_status()
        log.info("Nora alert sound sent successfully")
        return True
    except Exception as exc:
        log.error("Nora alert sound delivery failed: %s", exc)
        return False


def get_candles(symbol, interval):
    if not API_KEY:
        raise RuntimeError("TWELVE_DATA_API_KEY is missing")

    response = requests.get(
        "https://api.twelvedata.com/time_series",
        params={
            "symbol": symbol,
            "interval": interval,
            "outputsize": OUTPUT_SIZE,
            "timezone": "UTC",
            "apikey": API_KEY,
        },
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()

    if "values" not in payload:
        raise RuntimeError(f"Twelve Data error for {symbol} {interval}: {payload}")

    df = pd.DataFrame(payload["values"])
    for column in ("close", "high", "low"):
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.dropna(subset=["close", "high", "low"])
    # API returns newest first. Work chronologically and ignore the
    # newest candle because it may still be forming.
    df = df.iloc[::-1].reset_index(drop=True)
    if len(df) > 0:
        df = df.iloc[:-1].copy()

    if len(df) < 60:
        raise RuntimeError(
            f"Not enough closed candles for {symbol} {interval}: {len(df)}"
        )

    latest = df.iloc[-1]
    log.info(
        "Market data received: %s %s | closed_candles=%s | last_candle_utc=%s | close=%s",
        symbol, interval, len(df), latest["datetime"], latest["close"]
    )
    return df


def calculate_signal(symbol, interval, df=None):
    """Nora strategy v2: trend-aligned pullback with ADX and EMA200 confirmation."""
    if df is None:
        df = get_candles(symbol, interval)
    if len(df) < 220:
        log.info("Signal rejected: %s %s | reason=INSUFFICIENT_HISTORY_FOR_EMA200", symbol, interval)
        return None

    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    df["ema20"] = close.ewm(span=20, adjust=False).mean()
    df["ema50"] = close.ewm(span=50, adjust=False).mean()
    df["ema200"] = close.ewm(span=200, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    df["rsi"] = 100 - (100 / (1 + rs))

    previous_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - previous_close).abs(),
        (low - previous_close).abs(),
    ], axis=1).max(axis=1)
    atr_series = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    atr = float(atr_series.iloc[-1])

    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    smoothed_tr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / smoothed_tr
    minus_di = 100 * minus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / smoothed_tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, float("nan"))
    adx = float(dx.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1])

    current = df.iloc[-1]
    previous = df.iloc[-2]
    if pd.isna(current["rsi"]) or not math.isfinite(atr) or atr <= 0 or not math.isfinite(adx):
        log.info("Signal rejected: %s %s | reason=INDICATOR_NOT_READY", symbol, interval)
        return None

    rsi = float(current["rsi"])
    ema20 = float(current["ema20"])
    ema50 = float(current["ema50"])
    ema200 = float(current["ema200"])
    close_now = float(current["close"])
    ema20_slope = ema20 - float(df.iloc[-4]["ema20"])
    recent = df.iloc[-6:-1]

    # Balanced trend-pullback filters: preserve EMA alignment and directional
    # momentum, but remove the extra previous-candle breakout requirement that
    # was suppressing nearly every otherwise valid setup.
    bullish = (
        ema20 > ema50 > ema200
        and ema20_slope > 0
        and float(plus_di.iloc[-1]) > float(minus_di.iloc[-1])
    )
    bearish = (
        ema20 < ema50 < ema200
        and ema20_slope < 0
        and float(minus_di.iloc[-1]) > float(plus_di.iloc[-1])
    )
    touched_buy_zone = (recent["low"].astype(float) <= recent["ema20"].astype(float) + 0.35 * atr).any()
    touched_sell_zone = (recent["high"].astype(float) >= recent["ema20"].astype(float) - 0.35 * atr).any()
    candle_bullish = close_now > float(current["open"]) if "open" in df.columns else close_now > float(previous["close"])
    candle_bearish = close_now < float(current["open"]) if "open" in df.columns else close_now < float(previous["close"])
    not_chasing = abs(close_now - ema20) <= 1.10 * atr

    direction = None
    setup = None
    if (
        bullish and adx >= 15 and touched_buy_zone and candle_bullish
        and close_now > ema20 and 50 <= rsi <= 68 and not_chasing
    ):
        direction, setup = "BUY", "TREND_PULLBACK_V2_BALANCED"
    elif (
        bearish and adx >= 15 and touched_sell_zone and candle_bearish
        and close_now < ema20 and 32 <= rsi <= 50 and not_chasing
    ):
        direction, setup = "SELL", "TREND_PULLBACK_V2_BALANCED"

    if not direction:
        rejection_reasons = []
        if not (ema20 > ema50 > ema200) and not (ema20 < ema50 < ema200):
            rejection_reasons.append("EMA_ALIGNMENT")
        if ema20 > ema50 > ema200:
            if ema20_slope <= 0:
                rejection_reasons.append("BULLISH_SLOPE")
            if float(plus_di.iloc[-1]) <= float(minus_di.iloc[-1]):
                rejection_reasons.append("BULLISH_DI")
            if adx < 15:
                rejection_reasons.append("ADX_BELOW_15")
            if not touched_buy_zone:
                rejection_reasons.append("NO_BUY_PULLBACK")
            if not candle_bullish:
                rejection_reasons.append("CANDLE_NOT_BULLISH")
            if close_now <= ema20:
                rejection_reasons.append("CLOSE_NOT_ABOVE_EMA20")
            if not 50 <= rsi <= 68:
                rejection_reasons.append("BUY_RSI_OUT_OF_RANGE")
            if not not_chasing:
                rejection_reasons.append("PRICE_TOO_FAR_FROM_EMA20")
        elif ema20 < ema50 < ema200:
            if ema20_slope >= 0:
                rejection_reasons.append("BEARISH_SLOPE")
            if float(minus_di.iloc[-1]) <= float(plus_di.iloc[-1]):
                rejection_reasons.append("BEARISH_DI")
            if adx < 15:
                rejection_reasons.append("ADX_BELOW_15")
            if not touched_sell_zone:
                rejection_reasons.append("NO_SELL_PULLBACK")
            if not candle_bearish:
                rejection_reasons.append("CANDLE_NOT_BEARISH")
            if close_now >= ema20:
                rejection_reasons.append("CLOSE_NOT_BELOW_EMA20")
            if not 32 <= rsi <= 50:
                rejection_reasons.append("SELL_RSI_OUT_OF_RANGE")
            if not not_chasing:
                rejection_reasons.append("PRICE_TOO_FAR_FROM_EMA20")
        log.info(
            "Signal rejected: %s %s | candle=%s | reasons=%s | "
            "RSI=%.2f | ADX=%.2f | EMA20=%.8f | EMA50=%.8f | EMA200=%.8f",
            symbol, interval, current["datetime"],
            ",".join(rejection_reasons) or "NO_SETUP_CONFIRMED",
            rsi, adx, ema20, ema50, ema200
        )
        return None

    price = close_now
    stop_distance = 1.5 * atr
    target_distance = 3.0 * atr
    if direction == "BUY":
        stop_loss = price - stop_distance
        take_profit = price + target_distance
    else:
        stop_loss = price + stop_distance
        take_profit = price - target_distance

    log.info(
        "Signal approved: %s %s | candle=%s | strategy=NORA_V2 | setup=%s | "
        "direction=%s | RSI=%.2f | ADX=%.2f | RR=2.00",
        symbol, interval, current["datetime"], setup, direction, rsi, adx
    )
    return {
        "direction": direction,
        "setup": setup,
        "time": str(current["datetime"]),
        "price": price,
        "rsi": rsi,
        "atr": atr,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
    }

def format_signal(market, signal):
    price_digits = 5 if market["symbol"] == "EUR/USD" else 2
    # Twelve Data timestamps are requested in UTC; show only Iran time in Telegram alerts.
    candle_utc = datetime.strptime(
        signal["time"], "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=timezone.utc)
    tehran_tz = ZoneInfo("Asia/Tehran")
    candle_iran = candle_utc.astimezone(tehran_tz).strftime("%Y-%m-%d %H:%M:%S")
    signal_time_iran = datetime.now(tehran_tz).strftime("%Y-%m-%d %H:%M:%S")

    # Mark every actionable signal, regardless of setup, with a star.
    signal_label = f"{signal['direction']} ⭐"
    return (
        "NORA MARKET ALERT\n\n"
        f"Market: {market['label']}\n"
        f"Signal: {signal_label}\n"
        f"Signal issued (Iran / Tehran): {signal_time_iran}\n"
        f"Setup: {signal['setup']}\n"
        f"Timeframe: {market['interval']}\n"
        f"Price: {signal['price']:.{price_digits}f}\n"
        f"Stop Loss estimate: {signal['stop_loss']:.{price_digits}f}\n"
        f"Take Profit estimate: {signal['take_profit']:.{price_digits}f}\n"
        f"Candle time (Iran / Tehran): {candle_iran}\n"
        "Experimental signal only. Levels are estimates; MT4 demo execution is separate and broker acceptance is not guaranteed."
    )


def easter_sunday(year):
    """Return Gregorian Easter Sunday (Meeus/Jones/Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return datetime(year, month, day).date()


def fx_full_holidays(year):
    """Major full-day FX closures shared by the main retail FX week."""
    easter = easter_sunday(year)
    return {
        datetime(year, 1, 1).date(),       # New Year's Day
        easter - timedelta(days=2),       # Good Friday
        datetime(year, 12, 25).date(),    # Christmas Day
    }


def market_is_open(market, now_utc=None):
    """Return whether a market is currently tradable; crypto is 24/7."""
    if market["symbol"] != "EUR/USD":
        return True
    now_utc = now_utc or datetime.now(timezone.utc)
    new_york = now_utc.astimezone(ZoneInfo("America/New_York"))

    # Avoid generating FX alerts on the major full-day market holidays.
    if new_york.date() in fx_full_holidays(new_york.year):
        return False

    # Retail FX generally opens Sunday 17:00 and closes Friday 17:00
    # New York time. Using the NY timezone automatically handles DST.
    if new_york.weekday() == 5:
        return False
    if new_york.weekday() == 6:
        return new_york.hour >= 17
    if new_york.weekday() == 4:
        return new_york.hour < 17
    return True

def bot_loop():
    global state_storage_ready, last_scan_started_at, last_scan_completed_at, last_scan_errors, scan_cycle_count
    while not load_signal_state():
        log.error("Nora paused: durable signal history is unavailable; retrying in 60 seconds")
        time.sleep(60)
    log.info("Nora multi-market alert started")
    if not API_KEY:
        log.error("TWELVE_DATA_API_KEY is missing; add it privately in Render")
    if send_telegram(
        "NORA MARKET ALERT\n\n"
        "Telegram connection test: SUCCESS.\n"
        "Monitoring EUR/USD 15min, BTC/USD 15min and BTC/USD 1h.\n"
        "This is a test message, not a trading signal."
    ):
        log.info("Telegram startup test sent successfully")

    # A fresh Render instance has no durable local state. On the first
    # successful scan of each market, establish a baseline and never replay
    # a signal from a candle that was already closed before this process began.
    startup_baselined = set()

    while True:
        with status_lock:
            last_scan_started_at = datetime.now(timezone.utc).isoformat()
            last_scan_errors = []
        if DATABASE_URL and not save_signal_state():
            state_storage_ready = False
            log.error("Nora scan paused: PostgreSQL write check failed; retrying state load in 60 seconds")
            time.sleep(60)
            if load_signal_state():
                log.info("Durable state connection restored; scanning may resume")
            continue
        if DATABASE_URL and not state_storage_ready:
            log.error("Nora scan paused because durable state is not ready")
            time.sleep(60)
            continue
        notify_pending_mt5_results()
        # Retry any still-fresh tracked signals that may have missed the bridge
        # during a temporary network outage. The queue's primary key makes this
        # safe and idempotent even if the previous POST succeeded but its reply was lost.
        for pending_bridge_signal in list(open_signals):
            forward_signal_to_mt5_bridge(pending_bridge_signal)

        for market in MARKETS:
            if not market_is_open(market):
                log.info("Market closed; scan skipped: %s %s", market["symbol"], market["interval"])
                time.sleep(2)
                continue
            try:
                candles = get_candles(market["symbol"], market["interval"])
                check_signal_outcomes(market, candles)
                key = f"{market['symbol']}_{market['interval']}"
                first_scan_for_market = key not in startup_baselined
                startup_baselined.add(key)
                signal = calculate_signal(market["symbol"], market["interval"], candles)
                if signal:
                    alert_id = f"{signal['direction']}_{signal['time']}"
                    if first_scan_for_market:
                        last_alerts[key] = alert_id
                        save_signal_state()
                        log.info(
                            "Startup baseline: suppressed pre-existing signal %s %s %s | candle=%s",
                            market["symbol"], market["interval"],
                            signal["direction"], signal["time"]
                        )
                    elif alert_id != last_alerts.get(key):
                        # Stable candle-based IDs remain recognizable after restarts,
                        # even when the free instance's local state has been reset.
                        signal_number = stable_signal_number(market, signal)
                        numbered_message = f"Signal number: #{signal_number}\\n" + format_signal(market, signal)
                        # Persist the numbered signal and its SL/TP before delivery.
                        # If storage is unavailable, do not send an untrackable alert.
                        tracked = register_signal(market, signal)
                        if tracked is None:
                            log.error(
                                "Signal not sent: durable registration unavailable or duplicate | %s %s | candle=%s",
                                market["symbol"], market["interval"], signal["time"]
                            )
                        elif send_telegram(numbered_message):
                            last_alerts[key] = alert_id
                            if not save_signal_state():
                                log.error(
                                    "Signal #%s was delivered, but last-alert deduplication update failed",
                                    tracked["number"]
                                )
                            send_signal_sound()
                            forward_signal_to_mt5_bridge(tracked)
                            log.info(
                                "Signal sent and tracked: #%s %s %s %s | candle=%s | setup=%s",
                                tracked["number"], market["symbol"], market["interval"],
                                signal["direction"], signal["time"], signal["setup"]
                            )
                        else:
                            open_signals[:] = [
                                item for item in open_signals
                                if item.get("number") != tracked["number"]
                            ]
                            if not save_signal_state():
                                log.critical(
                                    "Telegram delivery failed and rollback could not be persisted for #%s",
                                    tracked["number"]
                                )
                            log.error(
                                "Signal delivery failed; registration rolled back where possible: %s %s %s | candle=%s",
                                market["symbol"], market["interval"],
                                signal["direction"], signal["time"]
                            )
                    else:
                        log.info(
                            "Duplicate suppressed: %s %s %s | candle=%s",
                            market["symbol"], market["interval"],
                            signal["direction"], signal["time"]
                        )
            except Exception as exc:
                with status_lock:
                    last_scan_errors.append(f"{market['symbol']} {market['interval']}: {type(exc).__name__}")
                log.exception(
                    "Market scan failed: %s %s",
                    market["symbol"], market["interval"],
                )
            # Small spacing helps avoid burst requests on free API plans.
            time.sleep(2)

        with status_lock:
            last_scan_completed_at = datetime.now(timezone.utc).isoformat()
            scan_cycle_count += 1
            completed_at = last_scan_completed_at
            error_count = len(last_scan_errors)
        log.info("SCAN_CYCLE_COMPLETED | cycle=%s | completed_at=%s | market_errors=%s",
                 scan_cycle_count, completed_at, error_count)
        time.sleep(POLL_SECONDS)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/mt5/next", "/mt5/results", "/mt5/queue-status"):
            if self.headers.get("Authorization", "") != f"Bearer {os.getenv('BRIDGE_API_TOKEN', '')}" or not os.getenv("BRIDGE_API_TOKEN"):
                return self._mt5_send(401, {"error": "unauthorized"})
            if not DATABASE_URL:
                return self._mt5_send(503, {"error": "database_unavailable"})
            try:
                import psycopg
                with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
                    if self.path == "/mt5/next":
                        with conn.transaction():
                            # Expire stale queue entries before selecting a signal.
                            allowed_symbols = sorted(mt4_allowed_symbols())
                            conn.execute("""
                                UPDATE nora_mt5_queue
                                SET status = 'expired', lease_until = NULL, updated_at = NOW()
                                WHERE status IN ('pending', 'claimed')
                                  AND COALESCE((payload->>'issued_at')::double precision, 0)
                                      < EXTRACT(EPOCH FROM NOW()) -
                                        CASE payload->>'timeframe'
                                          WHEN '5min' THEN 900
                                          WHEN '15min' THEN 2100
                                          WHEN '1h' THEN 7200
                                          ELSE 0
                                        END
                            """)
                            # Also expire previously queued symbols that are no longer
                            # explicitly allowed for this MT4 demo connector.
                            conn.execute("""
                                UPDATE nora_mt5_queue
                                SET status = 'expired', lease_until = NULL, updated_at = NOW()
                                WHERE status IN ('pending', 'claimed')
                                  AND UPPER(REPLACE(COALESCE(payload->>'symbol', ''), '/', '')) <> ALL(%s)
                            """, (allowed_symbols,))
                            row = conn.execute("""
                                SELECT signal_id, payload
                                FROM nora_mt5_queue
                                WHERE (status = 'pending'
                                   OR (status = 'claimed' AND lease_until <= NOW()))
                                  AND UPPER(REPLACE(COALESCE(payload->>'symbol', ''), '/', '')) = ANY(%s)
                                  AND COALESCE((payload->>'issued_at')::double precision, 0)
                                      >= EXTRACT(EPOCH FROM NOW()) -
                                        CASE payload->>'timeframe'
                                          WHEN '5min' THEN 900
                                          WHEN '15min' THEN 2100
                                          WHEN '1h' THEN 7200
                                          ELSE 0
                                        END
                                ORDER BY created_at ASC
                                FOR UPDATE SKIP LOCKED
                                LIMIT 1
                            """, (allowed_symbols,)).fetchone()
                            payload = None
                            if row:
                                conn.execute("""
                                    UPDATE nora_mt5_queue
                                    SET status = 'claimed',
                                        attempts = attempts + 1,
                                        lease_until = NOW() + INTERVAL '90 seconds',
                                        updated_at = NOW()
                                    WHERE signal_id = %s
                                """, (row[0],))
                                payload = row[1] if isinstance(row[1], dict) else json.loads(row[1])
                                payload["id"] = row[0]
                        return self._mt5_send(200, {"signal": payload, "server_time_utc": int(time.time())})
                    if self.path == "/mt5/results":
                        rows = conn.execute("""
                            SELECT signal_id, status, result, updated_at
                            FROM nora_mt5_queue
                            WHERE result IS NOT NULL
                            ORDER BY updated_at DESC
                            LIMIT 50
                        """).fetchall()
                        items = []
                        for row in rows:
                            result = row[2] if isinstance(row[2], dict) else json.loads(row[2])
                            items.append({"id": row[0], "status": row[1], "details": result.get("details", ""), "received_at": result.get("received_at")})
                        return self._mt5_send(200, {"results": items})
                    counts = conn.execute("""
                        SELECT status, COUNT(*) FROM nora_mt5_queue GROUP BY status
                    """).fetchall()
                    return self._mt5_send(200, {"status": "ok", "queue": {row[0]: row[1] for row in counts}})
            except Exception:
                log.exception("MT5 durable queue request failed")
                return self._mt5_send(503, {"error": "queue_unavailable"})

        if self.path == "/alerts":
            # Expose configured markets and tracked alerts separately from /health.
            with status_lock:
                completed = last_scan_completed_at
                errors = list(last_scan_errors)
                cycles = scan_cycle_count

            # Snapshot mutable signal state before serializing the response.
            tracked_state = json.loads(json.dumps({
                "open_signals": open_signals,
                "recent_outcomes": outcome_history[-20:],
            }))
            active_markets = []
            for market in MARKETS:
                market_key = market["symbol"] + " " + market["interval"]
                market_error = next(
                    (error for error in errors if error.startswith(market_key)),
                    None,
                )
                market_open = market_is_open(market)
                active_markets.append({
                    "symbol": market["symbol"],
                    "label": market["label"],
                    "timeframe": market["interval"],
                    "status": "error" if market_error else ("active" if market_open else "closed"),
                    "last_error": market_error,
                    "open_signal_count": sum(
                        1 for item in tracked_state["open_signals"]
                        if item.get("symbol") == market["symbol"]
                        and item.get("interval") == market["interval"]
                    ),
                })

            payload = {
                "status": "ok",
                "scanner": "running" if completed else "starting",
                "last_scan_completed_at": completed,
                "scan_cycle_count": cycles,
                "market_errors": errors,
                "monitored_markets": active_markets,
                "open_signals": tracked_state["open_signals"],
                "open_signal_count": len(tracked_state["open_signals"]),
                "recent_outcomes": tracked_state["recent_outcomes"],
            }
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/metrics":
            with status_lock:
                completed = last_scan_completed_at
                errors = list(last_scan_errors)
                cycles = scan_cycle_count

            closed = list(outcome_history)
            wins = sum(1 for item in closed if item.get("outcome") == "TAKE_PROFIT")
            losses = sum(1 for item in closed if item.get("outcome") == "STOP_LOSS")
            decided = wins + losses
            by_market = {}
            for market in MARKETS:
                key = market["symbol"] + " " + market["interval"]
                market_results = [
                    item for item in closed
                    if item.get("symbol") == market["symbol"]
                    and item.get("interval") == market["interval"]
                ]
                market_wins = sum(1 for item in market_results if item.get("outcome") == "TAKE_PROFIT")
                market_losses = sum(1 for item in market_results if item.get("outcome") == "STOP_LOSS")
                market_decided = market_wins + market_losses
                by_market[key] = {
                    "closed_signals": len(market_results),
                    "take_profit": market_wins,
                    "stop_loss": market_losses,
                    "win_rate_percent": round(100 * market_wins / market_decided, 2) if market_decided else None,
                    "open_signals": sum(1 for item in open_signals if item.get("symbol") == market["symbol"] and item.get("interval") == market["interval"]),
                }
            payload = {
                "status": "ok",
                "signals_registered_total": signal_counter,
                "open_signals": len(open_signals),
                "closed_signals": len(closed),
                "take_profit": wins,
                "stop_loss": losses,
                "win_rate_percent": round(100 * wins / decided, 2) if decided else None,
                "performance_note": "Win rate covers outcomes tracked after this update; null means no closed results yet.",
                "outcomes_by_market": by_market,
                "last_scan_completed_at": completed,
                "scan_cycle_count": cycles,
                "market_errors": errors,
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/health/live":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"web_server":"alive"}')
            return

        with status_lock:
            started = last_scan_started_at
            completed = last_scan_completed_at
            errors = list(last_scan_errors)
            cycles = scan_cycle_count

        now = datetime.now(timezone.utc)
        completed_dt = None
        if completed:
            try:
                completed_dt = datetime.fromisoformat(completed)
            except ValueError:
                completed_dt = None
        age_seconds = int((now - completed_dt).total_seconds()) if completed_dt else None
        # A scan normally takes under a minute; allow two full polling intervals
        # plus a buffer before declaring the scanner stale.
        stale_after = (2 * POLL_SECONDS) + 120
        healthy = completed_dt is not None and age_seconds <= stale_after and not errors
        payload = {
            "status": "healthy" if healthy else "degraded",
            "web_server": "alive",
            "scanner": "running" if healthy else "stale_or_degraded",
            "last_scan_started_at": started,
            "last_scan_completed_at": completed,
            "last_scan_age_seconds": age_seconds,
            "scan_cycle_count": cycles,
            "market_errors": errors,
            "stale_after_seconds": stale_after,
        }
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200 if healthy else 503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path not in ("/mt5/signal", "/mt5/result"):
            return self._mt5_send(404, {"error": "not_found"})
        if self.headers.get("Authorization", "") != f"Bearer {os.getenv('BRIDGE_API_TOKEN', '')}" or not os.getenv("BRIDGE_API_TOKEN"):
            return self._mt5_send(401, {"error": "unauthorized"})
        if not DATABASE_URL:
            return self._mt5_send(503, {"error": "database_unavailable"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size < 2 or size > 16384:
                return self._mt5_send(413, {"error": "invalid_body_size"})
            data = json.loads(self.rfile.read(size).decode("utf-8"))
        except Exception:
            return self._mt5_send(400, {"error": "invalid_json"})

        try:
            import psycopg
            if self.path == "/mt5/signal":
                required = ("id", "symbol", "timeframe", "direction", "entry", "stop_loss", "take_profit", "issued_at")
                if any(key not in data for key in required):
                    return self._mt5_send(400, {"error": "missing_fields"})
                if not mt4_symbol_allowed(data.get("symbol")):
                    return self._mt5_send(422, {"error": "symbol_not_allowed_for_mt4_demo"})
                max_age = {"5min": 900, "15min": 2100, "1h": 7200}
                if data["timeframe"] not in max_age:
                    return self._mt5_send(400, {"error": "unsupported_timeframe"})
                try:
                    issued_at = float(data["issued_at"])
                    entry, sl, tp = (float(data[key]) for key in ("entry", "stop_loss", "take_profit"))
                except (TypeError, ValueError):
                    return self._mt5_send(400, {"error": "invalid_signal_values"})
                now_ts = time.time()
                if issued_at <= 0 or issued_at > now_ts + 60:
                    return self._mt5_send(400, {"error": "invalid_issued_at"})
                if now_ts - issued_at > max_age[data["timeframe"]]:
                    return self._mt5_send(409, {"error": "stale_signal"})
                if data["direction"] not in ("BUY", "SELL") or min(entry, sl, tp) <= 0 or len(str(data["id"])) > 100:
                    return self._mt5_send(400, {"error": "invalid_signal"})
                if data["direction"] == "BUY" and not (sl < entry < tp):
                    return self._mt5_send(400, {"error": "invalid_buy_levels"})
                if data["direction"] == "SELL" and not (tp < entry < sl):
                    return self._mt5_send(400, {"error": "invalid_sell_levels"})
                payload = {
                    "symbol": str(data["symbol"]), "timeframe": str(data["timeframe"]),
                    "direction": data["direction"], "entry": entry, "stop_loss": sl,
                    "take_profit": tp, "issued_at": int(issued_at)
                }
                with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
                    row = conn.execute("""
                        INSERT INTO nora_mt5_queue (signal_id, payload)
                        VALUES (%s, %s::jsonb)
                        ON CONFLICT (signal_id) DO NOTHING
                        RETURNING signal_id
                    """, (str(data["id"]), json.dumps(payload))).fetchone()
                if row:
                    log.info("MT5 signal durably queued: %s", data["id"])
                    return self._mt5_send(202, {"accepted": True, "duplicate": False})
                return self._mt5_send(200, {"accepted": True, "duplicate": True})

            signal_id = str(data.get("id", ""))
            status = str(data.get("status", ""))
            if not signal_id or status not in ("executed", "placed", "rejected", "failed", "dry_run"):
                return self._mt5_send(400, {"error": "invalid_result"})
            result_payload = {"status": status, "details": str(data.get("details", ""))[:500], "received_at": time.time()}
            with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
                row = conn.execute("""
                    UPDATE nora_mt5_queue
                    SET status = %s, result = %s::jsonb, notification_pending = TRUE,
                        lease_until = NULL, updated_at = NOW()
                    WHERE signal_id = %s AND result IS NULL
                    RETURNING signal_id
                """, (status, json.dumps(result_payload), signal_id)).fetchone()
                if not row:
                    existing = conn.execute(
                        "SELECT signal_id FROM nora_mt5_queue WHERE signal_id = %s",
                        (signal_id,),
                    ).fetchone()
                    if not existing:
                        return self._mt5_send(404, {"error": "signal_not_found"})
                    return self._mt5_send(200, {"recorded": True, "duplicate": True})
            # Persist first, notify second. If Telegram is unavailable, the
            # scanner worker retries because notification_sent_at stays NULL.
            notify_pending_mt5_results()
            return self._mt5_send(200, {"recorded": True, "duplicate": False})
        except Exception:
            log.exception("MT5 durable queue write failed")
            return self._mt5_send(503, {"error": "queue_unavailable"})

    def _mt5_send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def start_server():
    port = int(os.environ.get("PORT", 10000))
    server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
    log.info("Health server running on port %s", port)
    server.serve_forever()


if __name__ == "__main__":
    threading.Thread(target=start_server, daemon=True).start()
    bot_loop()
