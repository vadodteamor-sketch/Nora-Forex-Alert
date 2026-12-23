import hashlib
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nora-mt5-bridge")

TOKEN = os.getenv("BRIDGE_API_TOKEN", "")
BACKEND_URL = os.getenv("NORA_BACKEND_URL", "").rstrip("/")
PORT = int(os.getenv("PORT", "10000"))
TIMEOUT_SECONDS = 20


def token_fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def send_json(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def authorized(handler):
    supplied = handler.headers.get("Authorization", "")
    expected = f"Bearer {TOKEN}"
    if TOKEN and supplied == expected:
        return True
    candidate = supplied[7:] if supplied.startswith("Bearer ") else supplied
    log.warning(
        "Bridge auth mismatch expected_fp=%s received_fp=%s received_length=%s bearer_prefix=%s",
        token_fingerprint(TOKEN) if TOKEN else "unset",
        token_fingerprint(candidate),
        len(candidate),
        supplied.startswith("Bearer "),
    )
    return False


def backend_request(method, path, payload=None):
    if not BACKEND_URL or not TOKEN:
        return None, 503, {"error": "backend_not_configured"}
    try:
        response = requests.request(
            method,
            BACKEND_URL + path,
            headers={"Authorization": f"Bearer {TOKEN}"},
            json=payload,
            timeout=TIMEOUT_SECONDS,
        )
        try:
            data = response.json()
        except ValueError:
            data = {"error": "invalid_backend_response"}
        return response, response.status_code, data
    except requests.RequestException:
        log.exception("Durable queue backend request failed: %s %s", method, path)
        return None, 503, {"error": "backend_unavailable"}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            _, status, data = backend_request("GET", "/mt5/queue-status")
            if status == 200 and data.get("status") == "ok":
                return send_json(self, 200, {
                    "status": "ok",
                    "component": "nora-mt5-bridge",
                    "queue": "postgresql",
                })
            return send_json(self, 503, {
                "status": "degraded",
                "component": "nora-mt5-bridge",
                "error": data.get("error", "backend_unavailable"),
            })

        if not authorized(self):
            return send_json(self, 401, {"error": "unauthorized"})
        routes = {
            "/next": "/mt5/next",
            "/results": "/mt5/results",
        }
        backend_path = routes.get(self.path)
        if not backend_path:
            return send_json(self, 404, {"error": "not_found"})
        _, status, data = backend_request("GET", backend_path)
        if self.path == "/next" and status == 200:
            signal = data.get("signal") if isinstance(data, dict) else None
            if signal:
                log.info("Bridge poll delivered signal id=%s", signal.get("id", "unknown"))
            else:
                log.info("Bridge poll queue empty")
        return send_json(self, status, data)

    def do_POST(self):
        if not authorized(self):
            return send_json(self, 401, {"error": "unauthorized"})
        routes = {
            "/signal": "/mt5/signal",
            "/result": "/mt5/result",
        }
        backend_path = routes.get(self.path)
        if not backend_path:
            return send_json(self, 404, {"error": "not_found"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size < 2 or size > 16384:
                return send_json(self, 413, {"error": "invalid_body_size"})
            payload = json.loads(self.rfile.read(size).decode("utf-8"))
        except Exception:
            return send_json(self, 400, {"error": "invalid_json"})
        _, status, data = backend_request("POST", backend_path, payload)
        if self.path == "/result":
            log.info("Bridge result received id=%s status=%s http=%s details=%s",
                     payload.get("id", "unknown"), payload.get("status", "unknown"), status,
                     payload.get("details", "no_details"))
        if status >= 500:
            log.error("Backend returned %s for %s", status, self.path)
        return send_json(self, status, data)

    def log_message(self, fmt, *args):
        # Log request origin metadata only. Never log the Authorization value.
        user_agent = self.headers.get("User-Agent", "-")
        has_authorization = bool(self.headers.get("Authorization", ""))
        log.info(
            "HTTP %s auth_present=%s user_agent=%r - %s",
            self.client_address[0],
            has_authorization,
            user_agent,
            fmt % args,
        )


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("BRIDGE_API_TOKEN must be configured; refusing to start an unauthenticated bridge")
    if not BACKEND_URL:
        raise RuntimeError("NORA_BACKEND_URL must be configured; refusing to start without durable queue backend")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("Nora MT5 bridge proxy listening on port %s with PostgreSQL-backed queue", PORT)
    server.serve_forever()
