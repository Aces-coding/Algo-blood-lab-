"""
Read-only Kalshi Demo API connector (strictly locked to KALSHI_ENV=demo).

Safety guarantees:
  - Refuses to initialize or call any endpoint unless KALSHI_ENV == "demo"
    AND KALSHI_API_BASE points to a demo host (blocks prod/live hosts unconditionally).
  - Supports public read-only Demo market/orderbook queries with zero credentials.
  - Supports optional signed Demo reads (balance/positions) using
    KALSHI_API_KEY_ID + KALSHI_PRIVATE_KEY_PEM (or KALSHI_PRIVATE_KEY_PATH).
  - Gracefully handles missing `cryptography` package or unreachable network.
  - NEVER places real-money or live orders.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from risk_guardrails import RiskConfig, RiskGuardrails, enforce_paper_mode
from session_filter import check_session_access


DEFAULT_DEMO_BASE = "https://demo-api.kalshi.co/trade-api/v2"
USER_AGENT = "aces-algo-blood-lab/3.0 (paper-kalshi-demo-readonly)"

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    HAS_CRYPTOGRAPHY = True
except ImportError:
    HAS_CRYPTOGRAPHY = False


class KalshiDemoLockError(RuntimeError):
    """Raised when KALSHI_ENV or KALSHI_API_BASE violates strict demo-only lock."""


def enforce_kalshi_demo_mode(
    env_value: Optional[str] = None,
    api_base: Optional[str] = None,
    exit_on_fail: bool = True,
) -> Tuple[str, str]:
    """Strictly enforce KALSHI_ENV=demo and block non-demo API base URLs."""
    raw_env = os.environ.get("KALSHI_ENV", "demo") if env_value is None else env_value
    cleaned_env = str(raw_env).strip().lower()
    raw_base = (os.environ.get("KALSHI_API_BASE", DEFAULT_DEMO_BASE) if api_base is None else api_base).strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw_base)
    host = (parsed.hostname or "").lower()

    error_msg: Optional[str] = None
    if cleaned_env != "demo":
        error_msg = (
            f"[HARD KALSHI DEMO LOCK] Refusing to run: KALSHI_ENV='{raw_env}'. "
            "This lab is strictly Demo-only. Set KALSHI_ENV=demo."
        )
    elif "demo" not in host:
        error_msg = (
            f"[HARD KALSHI DEMO LOCK] Refusing non-demo Kalshi host '{host}'. "
            f"Use {DEFAULT_DEMO_BASE}."
        )

    if error_msg:
        if exit_on_fail:
            print(error_msg, file=sys.stderr)
            raise SystemExit(1)
        raise KalshiDemoLockError(error_msg)

    return cleaned_env, raw_base


def _load_private_key_pem() -> Optional[bytes]:
    pem_env = os.environ.get("KALSHI_PRIVATE_KEY_PEM", "").strip()
    if pem_env:
        # Handle literal \n sequences pasted into Railway env vars
        normalized = pem_env.replace("\\n", "\n")
        return normalized.encode("utf-8")

    key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH", "").strip()
    if key_path:
        p = Path(key_path)
        if p.is_file():
            return p.read_bytes()
    return None


def _sign_request(timestamp_ms: str, method: str, path: str, pem_bytes: bytes) -> str:
    """Sign Kalshi API v2 request using RSA-PSS SHA256."""
    if not HAS_CRYPTOGRAPHY:
        raise RuntimeError("Install `cryptography` for signed Kalshi Demo API requests.")
    private_key = serialization.load_pem_private_key(pem_bytes, password=None)
    # Strip query string before signing per Kalshi v2 spec
    clean_path = path.split("?", 1)[0]
    message = f"{timestamp_ms}{method.upper()}{clean_path}".encode("utf-8")
    signature = private_key.sign(
        message,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
        hashes.SHA256(),
    )
    return base64.b64encode(signature).decode("utf-8")


def _sample_fallback_markets() -> List[Dict[str, Any]]:
    """Offline fallback demo preview markets used only when Kalshi Demo API is unreachable."""
    return [
        {
            "ticker": "KXBTC-DEMO-T92000",
            "title": "BTC above 92,000 at session close (Demo Fallback)",
            "yes_bid": 48,
            "yes_ask": 51,
            "spread_cents": 3,
            "volume": 1240,
            "open_interest": 3820,
            "source": "demo_offline_fallback",
        },
        {
            "ticker": "KXETH-DEMO-T3350",
            "title": "ETH above 3,350 at session close (Demo Fallback)",
            "yes_bid": 44,
            "yes_ask": 47,
            "spread_cents": 3,
            "volume": 790,
            "open_interest": 2110,
            "source": "demo_offline_fallback",
        },
        {
            "ticker": "KXSPX-DEMO-OPEN",
            "title": "S&P 500 positive during NYC Open (Demo Fallback)",
            "yes_bid": 52,
            "yes_ask": 55,
            "spread_cents": 3,
            "volume": 950,
            "open_interest": 2650,
            "source": "demo_offline_fallback",
        },
    ]


class KalshiDemoClient:
    """Strictly read-only Kalshi Demo API client (zero order placement methods)."""

    def __init__(self, timeout: float = 5.0) -> None:
        enforce_paper_mode(exit_on_fail=True)
        _, base_url = enforce_kalshi_demo_mode(exit_on_fail=True)
        self.api_base = base_url
        self.timeout = timeout

    def _get(self, path: str, signed: bool = False) -> Tuple[Optional[dict], Optional[str]]:
        enforce_kalshi_demo_mode(api_base=self.api_base, exit_on_fail=False)
        url = f"{self.api_base}{path}"
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

        if signed:
            key_id = os.environ.get("KALSHI_API_KEY_ID", "").strip()
            pem = _load_private_key_pem()
            if not key_id or not pem:
                return None, "missing_demo_credentials"
            if not HAS_CRYPTOGRAPHY:
                return None, "cryptography_not_installed"
            try:
                ts_ms = str(int(time.time() * 1000))
                parsed_path = urllib.parse.urlparse(url).path
                sig = _sign_request(ts_ms, "GET", parsed_path, pem)
                headers["KALSHI-ACCESS-KEY"] = key_id
                headers["KALSHI-ACCESS-TIMESTAMP"] = ts_ms
                headers["KALSHI-ACCESS-SIGNATURE"] = sig
            except Exception as exc:
                return None, f"signing_error:{type(exc).__name__}"

        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status != 200:
                    return None, f"http_{resp.status}"
                return json.loads(resp.read().decode("utf-8")), None
        except urllib.error.HTTPError as exc:
            return None, f"http_{exc.code}"
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None, "network_unreachable"

    def get_status(self) -> Dict[str, Any]:
        """Return safe connection & configuration booleans (zero secret values exposed)."""
        key_id_set = bool(os.environ.get("KALSHI_API_KEY_ID", "").strip())
        pem_set = _load_private_key_pem() is not None
        creds_configured = key_id_set and pem_set

        public_data, pub_err = self._get("/markets?limit=1&status=open", signed=False)
        public_reachable = public_data is not None

        auth_state = "demo_unconfigured"
        demo_balance_usd: Optional[float] = None
        if creds_configured:
            if not HAS_CRYPTOGRAPHY:
                auth_state = "error"
            else:
                bal_data, bal_err = self._get("/portfolio/balance", signed=True)
                if bal_data is not None and bal_err is None:
                    auth_state = "connected"
                    cents = bal_data.get("balance")
                    if isinstance(cents, (int, float)):
                        demo_balance_usd = round(float(cents) / 100.0, 2)
                else:
                    auth_state = "error"
        elif public_reachable:
            auth_state = "demo_unconfigured"

        return {
            "kalshi_env": "demo",
            "api_base_host": urllib.parse.urlparse(self.api_base).hostname or "demo-api.kalshi.co",
            "state": auth_state,
            "public_reachable": public_reachable,
            "public_error": pub_err,
            "key_id_configured": key_id_set,
            "private_key_configured": pem_set,
            "cryptography_available": HAS_CRYPTOGRAPHY,
            "demo_balance_usd": demo_balance_usd,
            "read_only": True,
        }

    def get_markets(self, limit: int = 12) -> Dict[str, Any]:
        """Fetch read-only open Kalshi Demo markets with top-of-book spreads."""
        safe_limit = max(1, min(25, int(limit)))
        data, err = self._get(f"/markets?limit={safe_limit}&status=open", signed=False)
        if data is None or not isinstance(data.get("markets"), list):
            return {
                "source": "demo_offline_fallback",
                "error": err or "empty_markets",
                "markets": _sample_fallback_markets(),
            }

        markets: List[Dict[str, Any]] = []
        for m in data["markets"][:safe_limit]:
            if not isinstance(m, dict):
                continue
            yb = int(m.get("yes_bid", 0) or 0)
            ya = int(m.get("yes_ask", 0) or 0)
            spread = max(0, ya - yb) if (ya > 0 and yb >= 0) else 0
            markets.append(
                {
                    "ticker": str(m.get("ticker", "")),
                    "title": str(m.get("title", "")),
                    "yes_bid": yb,
                    "yes_ask": ya,
                    "spread_cents": spread,
                    "volume": int(m.get("volume", 0) or 0),
                    "open_interest": int(m.get("open_interest", 0) or 0),
                    "source": "kalshi_demo_live",
                }
            )
        if not markets:
            return {
                "source": "demo_offline_fallback",
                "error": "no_open_demo_markets",
                "markets": _sample_fallback_markets(),
            }
        return {"source": "kalshi_demo_live", "error": None, "markets": markets}

    def score_market_paper_signal(
        self,
        ticker: str,
        yes_bid: int,
        yes_ask: int,
        volume: int = 500,
    ) -> Dict[str, Any]:
        """
        Read-only Trending Volume Breakout + strict 1:1 TP/SL preview on a Kalshi Demo contract.
        Checks session window, spread, depth proxy, and 1:1 symmetry. NEVER places orders.
        """
        enforce_paper_mode(exit_on_fail=False)
        enforce_kalshi_demo_mode(api_base=self.api_base, exit_on_fail=False)

        now_dt = datetime.now(timezone.utc)
        now_ts = now_dt.timestamp()
        sess_ok, sess_reason, sess_code = check_session_access(now_dt, asset_class="crypto")

        mid = (yes_bid + yes_ask) / 2.0 if (yes_bid > 0 and yes_ask >= yes_bid) else 50.0
        spread_cents = max(0, yes_ask - yes_bid)
        spread_bps = (spread_cents / mid) * 10000.0 if mid > 0 else 9999.0

        # Strict 1:1 TP/SL around contract probability price (capped safely to 1..99c)
        dist = 5.0
        if mid >= 50.0:
            side = "YES_LONG"
            tp = min(99.0, mid + dist)
            sl = max(1.0, mid - dist)
            rr_side = "LONG"
        else:
            side = "YES_SHORT"
            tp = max(1.0, mid - dist)
            sl = min(99.0, mid + dist)
            rr_side = "SHORT"

        # Symmetric adjustment if near 1c or 99c cap
        eff_dist = min(abs(tp - mid), abs(mid - sl))
        if eff_dist < 1.0:
            eff_dist = 1.0
        if rr_side == "LONG":
            tp, sl = mid + eff_dist, mid - eff_dist
        else:
            tp, sl = mid - eff_dist, mid + eff_dist

        est_depth_usd = float(volume) * 0.50
        guardrails = RiskGuardrails(
            RiskConfig(
                starting_equity=500.0,
                max_spread_bps=900.0,  # Kalshi binary contracts trade in 1c ticks
                min_l2_depth_usd=100.0,
                enforce_session_window=True,
            )
        )
        decision = guardrails.evaluate_entry(
            side=rr_side,
            entry=mid,
            tp=tp,
            sl=sl,
            spread_bps=spread_bps,
            l2_depth_usd=est_depth_usd,
            data_timestamp=now_ts,
            now_timestamp=now_ts,
            proposed_risk_usd=5.0,
            asset_class="crypto",
            tick_tolerance_override=0.01,
        )

        return {
            "ticker": ticker,
            "mode": "READ_ONLY_PAPER_PREVIEW",
            "order_placed": False,
            "suggested_side": side,
            "entry_cents": round(mid, 2),
            "tp_cents": round(tp, 2),
            "sl_cents": round(sl, 2),
            "strict_1to1_r": round(decision.r_multiple, 3) if decision.r_multiple else 1.0,
            "spread_cents": spread_cents,
            "spread_bps": round(spread_bps, 1),
            "session_active": sess_ok,
            "session_code": sess_code,
            "session_reason": sess_reason,
            "guardrail_allowed": decision.allowed,
            "guardrail_reason": decision.reason,
        }
