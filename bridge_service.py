import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import logging
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nora-mt5-bridge")

TOKEN = os.getenv("BRIDGE_API_TOKEN", "")
PORT = int(os.getenv("PORT", "10000"))
LEASE_SECONDS = int(os.getenv("BRIDGE_LEASE_SECONDS", "90"))
lock = threading.Lock()
queue = []
known_ids = set()
results = []

def authorized(handler):
    supplied = handler.headers.get("Authorization", "")
    return bool(TOKEN) and supplied == f"Bearer {TOKEN}"

def send_json(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            return send_json(self, 200, {"status": "ok", "component": "nora-mt5-bridge"})
        if not authorized(self):
            return send_json(self, 401, {"error": "unauthorized"})
        if self.path == "/next":
            now = time.time()
            with lock:
                for item in queue:
                    if item["status"] == "claimed" and item["lease_until"] <= now:
                        item["status"] = "pending"
                item = next((x for x in queue if x["status"] == "pending"), None)
                if item:
                    item["status"] = "claimed"
                    item["lease_until"] = now + LEASE_SECONDS
                    item["attempts"] += 1
                    payload = {k: item[k] for k in ("id", "symbol", "timeframe", "direction", "entry", "stop_loss", "take_profit", "issued_at")}
                else:
                    payload = None
            return send_json(self, 200, {"signal": payload})
        if self.path == "/results":
            with lock:
                snapshot = list(results[-50:])
            return send_json(self, 200, {"results": snapshot})
        return send_json(self, 404, {"error": "not_found"})

    def do_POST(self):
        if not authorized(self):
            return send_json(self, 401, {"error": "unauthorized"})
        if self.path not in ("/signal", "/result"):
            return send_json(self, 404, {"error": "not_found"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size < 2 or size > 16384:
                return send_json(self, 413, {"error": "invalid_body_size"})
            data = json.loads(self.rfile.read(size).decode("utf-8"))
        except Exception:
            return send_json(self, 400, {"error": "invalid_json"})

        if self.path == "/signal":
            required = ("id", "symbol", "timeframe", "direction", "entry", "stop_loss", "take_profit", "issued_at")
            if any(k not in data for k in required):
                return send_json(self, 400, {"error": "missing_fields"})
            max_age_by_timeframe = {"5min": 900, "15min": 2100, "1h": 7200}
            if data["timeframe"] not in max_age_by_timeframe:
                return send_json(self, 400, {"error": "unsupported_timeframe"})
            try:
                issued_at = float(data["issued_at"])
            except (TypeError, ValueError):
                return send_json(self, 400, {"error": "invalid_issued_at"})
            now = time.time()
            if issued_at <= 0 or issued_at > now + 60:
                return send_json(self, 400, {"error": "invalid_issued_at"})
            if now - issued_at > max_age_by_timeframe[data["timeframe"]]:
                return send_json(self, 409, {"error": "stale_signal"})
            if data["direction"] not in ("BUY", "SELL"):
                return send_json(self, 400, {"error": "invalid_direction"})
            try:
                entry, sl, tp = (float(data[k]) for k in ("entry", "stop_loss", "take_profit"))
            except (TypeError, ValueError):
                return send_json(self, 400, {"error": "invalid_prices"})
            if min(entry, sl, tp) <= 0 or len(str(data["id"])) > 100:
                return send_json(self, 400, {"error": "invalid_signal"})
            if data["direction"] == "BUY" and not (sl < entry < tp):
                return send_json(self, 400, {"error": "invalid_buy_levels"})
            if data["direction"] == "SELL" and not (tp < entry < sl):
                return send_json(self, 400, {"error": "invalid_sell_levels"})
            signal_id = str(data["id"])
            with lock:
                if signal_id in known_ids:
                    return send_json(self, 200, {"accepted": True, "duplicate": True})
                item = {
                    "id": signal_id, "symbol": str(data["symbol"]),
                    "timeframe": str(data["timeframe"]), "direction": data["direction"],
                    "entry": entry, "stop_loss": sl, "take_profit": tp,
                    "issued_at": int(issued_at), "status": "pending",
                    "lease_until": 0, "attempts": 0,
                }
                queue.append(item)
                known_ids.add(item["id"])
                # Keep the prototype bounded; do not silently grow forever.
                if len(queue) > 500:
                    old = queue.pop(0)
                    known_ids.discard(old["id"])
            log.info("Signal accepted: %s %s %s", data["id"], data["symbol"], data["direction"])
            return send_json(self, 202, {"accepted": True, "duplicate": False})

        signal_id = str(data.get("id", ""))
        status = str(data.get("status", ""))
        if not signal_id or status not in ("executed", "placed", "rejected", "failed", "dry_run"):
            return send_json(self, 400, {"error": "invalid_result"})
        with lock:
            item = next((x for x in queue if x["id"] == signal_id), None)
            if item:
                item["status"] = "completed"
            results.append({"id": signal_id, "status": status, "details": str(data.get("details", ""))[:500], "received_at": time.time()})
        return send_json(self, 200, {"recorded": True})

    def log_message(self, fmt, *args):
        return

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("BRIDGE_API_TOKEN must be configured; refusing to start an unauthenticated bridge")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("Nora MT5 bridge listening on port %s", PORT)
    server.serve_forever()
