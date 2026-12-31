"""
Railway-ready pure Python 3.12+ stdlib HTTP server for Aces Algo Lab.

Hard safety locks:
  - Exits immediately if TRADING_ENV != "paper" OR KALSHI_ENV != "demo".
  - Re-validates both locks on API handlers.
  - Strict static file allowlist (index.html, styles.css, app.js, favicon.svg ONLY).
  - Strict CSP (zero inline scripts/styles, zero eval), Cache-Control: no-store on /api/*.
  - Optional PBKDF2-SHA256 dashboard lock via DASH_PASSWORD with HttpOnly; SameSite=Strict cookie.
  - Read-only Kalshi Demo connector (NEVER places real-money orders).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from dataclasses import asdict
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from algo_engine import LOCKED_STRATEGY_MODE
from assets_config import class_average_friction_summary
from kalshi_client import KalshiDemoClient, KalshiDemoLockError, enforce_kalshi_demo_mode
from risk_guardrails import PaperLockError, enforce_paper_mode
from scenario_runner import run_multi_asset_comparison
from session_filter import describe_session_status


# HARD STARTUP LOCKS — runs unconditionally before server binds any port.
enforce_paper_mode(exit_on_fail=True)
enforce_kalshi_demo_mode(exit_on_fail=True)

ROOT_DIR = Path(__file__).resolve().parent

STATIC_ALLOWLIST: Dict[str, Tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'"
)

# Optional DASH_PASSWORD authentication (PBKDF2-SHA256 + HMAC session cookie)
_RAW_PASSWORD = os.environ.get("DASH_PASSWORD", "")
AUTH_ENABLED = bool(_RAW_PASSWORD)
_PBKDF2_SALT = secrets.token_bytes(16)
_PBKDF2_ITERATIONS = 120_000
_PASSWORD_HASH = (
    hashlib.pbkdf2_hmac("sha256", _RAW_PASSWORD.encode("utf-8"), _PBKDF2_SALT, _PBKDF2_ITERATIONS)
    if AUTH_ENABLED
    else b""
)
_COOKIE_SECRET = secrets.token_bytes(32)
COOKIE_NAME = "aces_algo_session"


def _verify_password(candidate: str) -> bool:
    if not AUTH_ENABLED:
        return True
    derived = hashlib.pbkdf2_hmac("sha256", candidate.encode("utf-8"), _PBKDF2_SALT, _PBKDF2_ITERATIONS)
    return hmac.compare_digest(derived, _PASSWORD_HASH)


def _issue_session_token() -> str:
    exp = int(time.time()) + 86400
    payload = f"{exp}".encode("utf-8")
    sig = hmac.new(_COOKIE_SECRET, payload, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def _verify_session_token(token: str) -> bool:
    if not token or "." not in token:
        return False
    exp_str, sig = token.split(".", 1)
    try:
        if int(exp_str) < int(time.time()):
            return False
    except ValueError:
        return False
    expected = hmac.new(_COOKIE_SECRET, exp_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


class AlgoLabHandler(BaseHTTPRequestHandler):
    server_version = "AcesAlgoLab/3.0"

    def log_message(self, format: str, *args: Any) -> None:
        # Concise request logging without exposing cookies or auth headers.
        sys.stderr.write(f"[http] {self.command} {self.path.split('?', 1)[0]} -> {args[1] if len(args) > 1 else ''}\n")

    def _add_security_headers(self, is_api: bool = False) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP_HEADER)
        if is_api:
            self.send_header("Cache-Control", "no-store, max-age=0")

    def _send_json(self, status_code: int, payload: Dict[str, Any], extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._add_security_headers(is_api=True)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, status_code: int, content_type: str, data: bytes) -> None:
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self._add_security_headers(is_api=False)
        self.end_headers()
        self.wfile.write(data)

    def _is_authenticated(self) -> bool:
        if not AUTH_ENABLED:
            return True
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return False
        jar = cookies.SimpleCookie()
        try:
            jar.load(raw_cookie)
        except cookies.CookieError:
            return False
        morsel = jar.get(COOKIE_NAME)
        return bool(morsel and _verify_session_token(morsel.value))

    def _check_runtime_locks(self) -> bool:
        try:
            enforce_paper_mode(exit_on_fail=False)
            enforce_kalshi_demo_mode(exit_on_fail=False)
            return True
        except (PaperLockError, KalshiDemoLockError) as exc:
            self._send_json(403, {"ok": False, "error": str(exc)})
            return False

    def _read_json_body(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None, "invalid_content_length"
        if length < 0 or length > 65_536:
            return None, "payload_too_large"
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, "invalid_json"
        if not isinstance(data, dict):
            return None, "expected_json_object"
        return data, None

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        # Reject path traversal immediately
        if ".." in path or "\\" in path or "\x00" in path:
            self._send_json(403, {"ok": False, "error": "forbidden"})
            return

        if path == "/api/health":
            if not self._check_runtime_locks():
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "mode": "paper",
                    "kalshi_env": "demo",
                    "strategy": LOCKED_STRATEGY_MODE,
                    "auth_enabled": AUTH_ENABLED,
                },
            )
            return

        if path == "/api/status":
            if not self._check_runtime_locks():
                return
            if not self._is_authenticated():
                self._send_json(401, {"ok": False, "error": "auth_required", "auth_enabled": True})
                return
            kalshi_status = KalshiDemoClient(timeout=3.5).get_status()
            self._send_json(
                200,
                {
                    "ok": True,
                    "mode": "paper",
                    "kalshi_env": "demo",
                    "strategy": LOCKED_STRATEGY_MODE,
                    "rr_invariant": "strict_1_to_1",
                    "session_status": describe_session_status(),
                    "auth_enabled": AUTH_ENABLED,
                    "kalshi": kalshi_status,
                },
            )
            return

        if path == "/api/kalshi/status":
            if not self._check_runtime_locks():
                return
            if not self._is_authenticated():
                self._send_json(401, {"ok": False, "error": "auth_required"})
                return
            self._send_json(200, {"ok": True, "kalshi": KalshiDemoClient(timeout=3.5).get_status()})
            return

        if path == "/api/kalshi/markets":
            if not self._check_runtime_locks():
                return
            if not self._is_authenticated():
                self._send_json(401, {"ok": False, "error": "auth_required"})
                return
            qs = parse_qs(parsed.query)
            try:
                limit = int(qs.get("limit", ["12"])[0])
            except ValueError:
                limit = 12
            res = KalshiDemoClient(timeout=4.0).get_markets(limit=limit)
            self._send_json(200, {"ok": True, **res})
            return

        # Strict static allowlist only — block .py, .json, .pem, .env, etc.
        if path in STATIC_ALLOWLIST:
            filename, content_type = STATIC_ALLOWLIST[path]
            file_path = ROOT_DIR / filename
            if file_path.is_file():
                self._send_bytes(200, content_type, file_path.read_bytes())
                return

        if any(path.endswith(ext) for ext in (".py", ".pem", ".key", ".env", ".json", ".blood", ".md", ".txt")):
            self._send_json(403, {"ok": False, "error": "forbidden"})
            return

        self._send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if ".." in path or "\\" in path or "\x00" in path:
            self._send_json(403, {"ok": False, "error": "forbidden"})
            return

        if not self._check_runtime_locks():
            return

        if path == "/api/auth/login":
            if not AUTH_ENABLED:
                self._send_json(200, {"ok": True, "auth_enabled": False})
                return
            body, err = self._read_json_body()
            if err or body is None:
                self._send_json(400, {"ok": False, "error": err or "bad_request"})
                return
            pw = str(body.get("password", ""))
            if not _verify_password(pw):
                self._send_json(401, {"ok": False, "error": "invalid_password"})
                return
            token = _issue_session_token()
            is_https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
            secure_attr = "; Secure" if is_https else ""
            cookie_val = f"{COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400{secure_attr}"
            self._send_json(200, {"ok": True, "authenticated": True}, extra_headers={"Set-Cookie": cookie_val})
            return

        if path == "/api/auth/logout":
            cookie_val = f"{COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
            self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie_val})
            return

        if not self._is_authenticated():
            self._send_json(401, {"ok": False, "error": "auth_required"})
            return

        if path == "/api/backtest":
            body, err = self._read_json_body()
            if err or body is None:
                self._send_json(400, {"ok": False, "error": err or "bad_request"})
                return
            try:
                days = int(body.get("days", 3))
                stop_bps = float(body.get("stop_bps", 40.0))
                seed = int(body.get("seed", 42))
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "invalid_parameters"})
                return

            if not (1 <= days <= 7):
                self._send_json(400, {"ok": False, "error": "days must be between 1 and 7"})
                return
            if not (10.0 <= stop_bps <= 200.0):
                self._send_json(400, {"ok": False, "error": "stop_bps must be between 10 and 200"})
                return

            session_filter = body.get("session_filter", "both")
            rows = run_multi_asset_comparison(days=days, stop_bps=stop_bps, seed=seed)
            if session_filter == "on":
                rows = [r for r in rows if r.session_filter_on]
            elif session_filter == "off":
                rows = [r for r in rows if not r.session_filter_on]

            self._send_json(
                200,
                {
                    "ok": True,
                    "strategy": LOCKED_STRATEGY_MODE,
                    "days": days,
                    "stop_bps": stop_bps,
                    "friction": class_average_friction_summary(stop_bps),
                    "results": [asdict(r) for r in rows],
                },
            )
            return

        if path == "/api/kalshi/paper-check":
            body, err = self._read_json_body()
            if err or body is None:
                self._send_json(400, {"ok": False, "error": err or "bad_request"})
                return
            ticker = str(body.get("ticker", "KXBTC-DEMO-T92000")).strip()[:64]
            try:
                yes_bid = int(body.get("yes_bid", 48))
                yes_ask = int(body.get("yes_ask", 51))
                volume = int(body.get("volume", 500))
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "invalid_market_numbers"})
                return
            if not (0 <= yes_bid <= 99 and 1 <= yes_ask <= 100 and yes_ask >= yes_bid):
                self._send_json(400, {"ok": False, "error": "invalid_bid_ask_range"})
                return

            score = KalshiDemoClient(timeout=3.5).score_market_paper_signal(
                ticker=ticker, yes_bid=yes_bid, yes_ask=yes_ask, volume=volume
            )
            self._send_json(200, {"ok": True, "score": score})
            return

        self._send_json(404, {"ok": False, "error": "not_found"})


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), AlgoLabHandler)
    print(f"[Aces Algo Lab v3] Listening on 0.0.0.0:{port} | TRADING_ENV=paper | KALSHI_ENV=demo")
    print(f"[Aces Algo Lab v3] {describe_session_status()}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down cleanly.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
