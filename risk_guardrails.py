"""
Strict risk & session guardrails for strictly paper/demo-only trading research.

Enforces unconditionally:
  1. Hard Paper/Demo Lock (TRADING_ENV must equal "paper"; exits on "live").
  2. DST-aware session window guard (NYC 09:30-11:00 ET, London 08:00-10:00, Tokyo 09:00-11:00).
     Blocks US stocks outside NYC Open; logs OUTSIDE_SESSION_WINDOW outside all 3 windows.
  3. Strict 1:1 TP/SL invariant (|TP - entry| == |entry - SL| within tick tolerance).
  4. Daily max drawdown kill-switch (default -3.0% / -$15.00 paper reference).
  5. Max risk per trade cap (default 1.0% of current equity).
  6. Max spread filter (bps), minimum L2 depth filter (USD).
  7. Stale-data timeout (>10 seconds pauses new entries).
  8. Consecutive-loss cooldown & circuit breaker.
  9. Max open positions cap (default 1).
"""

from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

from session_filter import check_session_access


class PaperLockError(RuntimeError):
    """Raised when TRADING_ENV is not strictly set to 'paper'."""


def enforce_paper_mode(env_value: Optional[str] = None, exit_on_fail: bool = True) -> str:
    """Verify TRADING_ENV is strictly 'paper'. Rejects 'live' and anything else."""
    raw = os.environ.get("TRADING_ENV", "paper") if env_value is None else env_value
    cleaned = str(raw).strip().lower()
    if cleaned != "paper":
        msg = (
            f"[HARD PAPER LOCK] Refusing to run: TRADING_ENV='{raw}'. "
            "This lab is strictly paper/demo-only. Set TRADING_ENV=paper."
        )
        if exit_on_fail:
            print(msg, file=sys.stderr)
            raise SystemExit(1)
        raise PaperLockError(msg)
    return cleaned


def check_one_to_one_tp_sl(
    side: str,
    entry: float,
    tp: float,
    sl: float,
    tick_tolerance: float = 0.01,
) -> Tuple[bool, float, str]:
    """Strictly assert 1:1 Take-Profit and Stop-Loss symmetry."""
    values = (entry, tp, sl, tick_tolerance)
    if any(not math.isfinite(v) for v in values):
        return False, 0.0, "non_finite_price"
    if entry <= 0.0 or tp <= 0.0 or sl <= 0.0:
        return False, 0.0, "non_positive_price"
    if tick_tolerance < 0.0:
        return False, 0.0, "invalid_tick_tolerance"

    normalized_side = side.strip().upper()
    if normalized_side == "LONG":
        risk = entry - sl
        reward = tp - entry
        if risk <= 0.0 or reward <= 0.0:
            return False, 0.0, "invalid_long_tp_sl_ordering"
    elif normalized_side == "SHORT":
        risk = sl - entry
        reward = entry - tp
        if risk <= 0.0 or reward <= 0.0:
            return False, 0.0, "invalid_short_tp_sl_ordering"
    else:
        return False, 0.0, f"invalid_side:{side}"

    r_multiple = reward / risk
    diff = abs(reward - risk)
    if diff > tick_tolerance:
        return (
            False,
            r_multiple,
            f"tp_sl_not_1_to_1:risk={risk:.6f},reward={reward:.6f},diff={diff:.6f}",
        )
    return True, r_multiple, "ok"


@dataclass
class RiskConfig:
    """Configurable paper-trading risk limits."""

    starting_equity: float = 500.0
    max_daily_drawdown_pct: float = 3.0
    max_daily_drawdown_usd: float = 15.0
    max_risk_per_trade_pct: float = 1.0
    max_spread_bps: float = 12.0
    min_l2_depth_usd: float = 25000.0
    max_stale_seconds: float = 10.0
    max_consecutive_losses: int = 3
    cooldown_bars: int = 4
    max_open_positions: int = 1
    tick_tolerance: float = 0.01
    enforce_session_window: bool = True

    def daily_loss_limit_usd(self) -> float:
        pct_limit = self.starting_equity * (self.max_daily_drawdown_pct / 100.0)
        return min(pct_limit, self.max_daily_drawdown_usd)


@dataclass
class GuardrailDecision:
    """Outcome of checking whether a candidate paper trade is permitted."""

    allowed: bool
    reason: str
    r_multiple: float = 0.0
    risk_usd: float = 0.0
    session_code: Optional[str] = None


@dataclass
class RiskGuardrails:
    """Stateful paper-trading risk guardrail controller."""

    config: RiskConfig = field(default_factory=RiskConfig)
    equity: float = field(init=False)
    peak_equity: float = field(init=False)
    max_drawdown_usd: float = 0.0
    daily_realized_pnl: float = 0.0
    open_positions: int = 0
    consecutive_losses: int = 0
    cooldown_remaining: int = 0
    kill_switch_active: bool = False
    kill_switch_trips: int = 0
    session_blocks: int = 0
    block_counts: Dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.equity = float(self.config.starting_equity)
        self.peak_equity = float(self.config.starting_equity)

    def _block(
        self,
        reason: str,
        r_multiple: float = 0.0,
        risk_usd: float = 0.0,
        is_session_block: bool = False,
    ) -> GuardrailDecision:
        key = reason.split(":", 1)[0]
        self.block_counts[key] = self.block_counts.get(key, 0) + 1
        if is_session_block:
            self.session_blocks += 1
        return GuardrailDecision(allowed=False, reason=reason, r_multiple=r_multiple, risk_usd=risk_usd)

    def total_blocks(self) -> int:
        return sum(self.block_counts.values())

    def max_drawdown_pct(self) -> float:
        if self.peak_equity <= 0.0:
            return 0.0
        return (self.max_drawdown_usd / self.peak_equity) * 100.0

    def position_qty_for_risk(self, entry: float, sl: float) -> Tuple[float, float]:
        stop_dist = abs(entry - sl)
        if stop_dist <= 0.0 or self.equity <= 0.0:
            return 0.0, 0.0
        max_risk_usd = self.equity * (self.config.max_risk_per_trade_pct / 100.0)
        qty = max_risk_usd / stop_dist
        return qty, max_risk_usd

    def evaluate_entry(
        self,
        *,
        side: str,
        entry: float,
        tp: float,
        sl: float,
        spread_bps: float,
        l2_depth_usd: float,
        data_timestamp: float,
        now_timestamp: float,
        proposed_risk_usd: float,
        asset_class: str = "crypto",
        env_value: Optional[str] = None,
        tick_tolerance_override: Optional[float] = None,
    ) -> GuardrailDecision:
        # 1. Hard paper lock
        try:
            enforce_paper_mode(env_value=env_value, exit_on_fail=False)
        except PaperLockError:
            return self._block("paper_lock_violation")

        # 2. DST-aware session window guard (NYC / London / Tokyo opens)
        active_session: Optional[str] = None
        if self.config.enforce_session_window:
            dt_utc = datetime.fromtimestamp(now_timestamp, tz=timezone.utc)
            sess_ok, sess_reason, active_session = check_session_access(dt_utc, asset_class=asset_class)
            if not sess_ok:
                return self._block(sess_reason, is_session_block=True)

        # 3. Daily drawdown kill-switch
        if self.kill_switch_active:
            return self._block("daily_kill_switch_active")

        # 4. Consecutive-loss cooldown
        if self.cooldown_remaining > 0:
            return self._block(f"cooldown_active:{self.cooldown_remaining}")

        # 5. Max open positions cap
        if self.open_positions >= self.config.max_open_positions:
            return self._block("max_open_positions_reached")

        # 6. Stale data timeout (> max_stale_seconds)
        age = now_timestamp - data_timestamp
        if age > self.config.max_stale_seconds:
            return self._block(f"stale_data:{age:.1f}s")

        # 7. Wide spread filter
        if spread_bps > self.config.max_spread_bps:
            return self._block(f"wide_spread:{spread_bps:.2f}bps")

        # 8. Minimum L2 depth filter
        if l2_depth_usd < self.config.min_l2_depth_usd:
            return self._block(f"thin_l2_depth:{l2_depth_usd:.0f}usd")

        # 9. Strict 1:1 TP/SL invariant guard
        tol = self.config.tick_tolerance if tick_tolerance_override is None else tick_tolerance_override
        ok_rr, r_mult, rr_reason = check_one_to_one_tp_sl(
            side=side,
            entry=entry,
            tp=tp,
            sl=sl,
            tick_tolerance=tol,
        )
        if not ok_rr:
            return self._block(rr_reason, r_multiple=r_mult)

        # 10. Max risk per trade cap
        max_allowed_risk = self.equity * (self.config.max_risk_per_trade_pct / 100.0)
        if proposed_risk_usd <= 0.0 or proposed_risk_usd > (max_allowed_risk + 1e-6):
            return self._block(
                f"risk_per_trade_exceeded:{proposed_risk_usd:.2f}>{max_allowed_risk:.2f}",
                r_multiple=r_mult,
                risk_usd=proposed_risk_usd,
            )

        return GuardrailDecision(
            allowed=True,
            reason="ok",
            r_multiple=r_mult,
            risk_usd=proposed_risk_usd,
            session_code=active_session,
        )

    def record_trade_open(self) -> None:
        self.open_positions += 1

    def record_trade_close(self, pnl_usd: float) -> None:
        if self.open_positions > 0:
            self.open_positions -= 1

        self.equity += pnl_usd
        self.daily_realized_pnl += pnl_usd

        if self.equity > self.peak_equity:
            self.peak_equity = self.equity
        dd = self.peak_equity - self.equity
        if dd > self.max_drawdown_usd:
            self.max_drawdown_usd = dd

        if pnl_usd < 0.0:
            self.consecutive_losses += 1
            if self.consecutive_losses >= self.config.max_consecutive_losses:
                self.cooldown_remaining = self.config.cooldown_bars
                self.consecutive_losses = 0
        else:
            self.consecutive_losses = 0

        limit_usd = self.config.daily_loss_limit_usd()
        if not self.kill_switch_active and self.daily_realized_pnl <= -limit_usd:
            self.kill_switch_active = True
            self.kill_switch_trips += 1

    def tick_cooldown(self) -> None:
        if self.cooldown_remaining > 0:
            self.cooldown_remaining -= 1
