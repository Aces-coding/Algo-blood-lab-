"""
Locked Trending Volume Breakout paper engine with strict 1:1 TP/SL.

Strategy locked exclusively to:
  `trending_volume_breakout` (Volume-Delta Surge + Bid/Ask Imbalance).
Every trade enforces:
  - Strict 1:1 Take-Profit / Stop-Loss (|TP - entry| == |entry - SL|)
  - Exact R-multiple assertion
  - Per-asset-class spread, slippage, and fee accounting
  - DST-aware NYC / London / Tokyo open session window filtering
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from assets_config import AssetSpec
from live_orderbook_collector import MarketSnapshot
from risk_guardrails import RiskConfig, RiskGuardrails, check_one_to_one_tp_sl, enforce_paper_mode


LOCKED_STRATEGY_MODE = "trending_volume_breakout"


@dataclass
class ExecutionCostModel:
    """Honest round-trip trading friction model (in basis points; 1 bps = 0.01%)."""

    stop_distance_bps: float = 40.0
    spread_bps: float = 2.0
    slippage_bps_per_side: float = 1.0
    entry_fee_bps: float = 6.0
    exit_fee_bps: float = 6.0

    @classmethod
    def from_asset(cls, spec: AssetSpec, stop_distance_bps: float = 40.0) -> "ExecutionCostModel":
        return cls(
            stop_distance_bps=stop_distance_bps,
            spread_bps=spec.spread_bps,
            slippage_bps_per_side=spec.slippage_bps_per_side,
            entry_fee_bps=spec.entry_fee_bps,
            exit_fee_bps=spec.exit_fee_bps,
        )

    def round_trip_friction_bps(self, override_spread_bps: Optional[float] = None) -> float:
        spread = self.spread_bps if override_spread_bps is None else override_spread_bps
        return spread + (2.0 * self.slippage_bps_per_side) + self.entry_fee_bps + self.exit_fee_bps

    def net_breakeven_win_rate_pct(self, override_spread_bps: Optional[float] = None) -> float:
        f = self.round_trip_friction_bps(override_spread_bps=override_spread_bps)
        r = max(1e-9, self.stop_distance_bps)
        return min(100.0, (0.5 + (f / (2.0 * r))) * 100.0)


@dataclass
class TradeRecord:
    trade_id: int
    symbol: str
    asset_class: str
    session_code: Optional[str]
    side: str
    entry_bar: int
    exit_bar: int
    entry_price: float
    tp_price: float
    sl_price: float
    exit_price: float
    qty: float
    risk_usd: float
    gross_pnl_usd: float
    fees_and_slippage_usd: float
    net_pnl_usd: float
    gross_r_multiple: float
    net_r_multiple: float
    outcome: str


@dataclass
class BacktestSummary:
    group_label: str
    asset_class: str
    session_filter_on: bool
    trades: int
    wins: int
    losses: int
    win_rate_pct: float
    net_be_wr_pct: float
    net_pnl_usd: float
    net_expectancy_usd: float
    profit_factor: float
    max_drawdown_usd: float
    max_drawdown_pct: float
    kill_switch_trips: int
    guardrail_blocks: int
    session_blocks: int
    block_breakdown: Dict[str, int] = field(default_factory=dict)


def build_strict_1to1_order(
    side: str,
    entry_price: float,
    stop_distance_bps: float,
    tick_size: float = 0.01,
) -> Tuple[float, float, float]:
    """Construct (entry, tp, sl) snapped to tick_size so |TP - entry| == |entry - SL| EXACTLY."""
    decimals = max(0, len(f"{tick_size:.8f}".rstrip("0").split(".")[-1])) if tick_size < 1 else 0
    ticks_entry = round(entry_price / tick_size)
    entry = round(ticks_entry * tick_size, decimals)
    raw_dist = entry * (stop_distance_bps / 10000.0)
    ticks_dist = max(1, round(raw_dist / tick_size))
    dist = round(ticks_dist * tick_size, decimals)

    normalized = side.strip().upper()
    if normalized == "LONG":
        tp = round(entry + dist, decimals)
        sl = round(entry - dist, decimals)
    elif normalized == "SHORT":
        tp = round(entry - dist, decimals)
        sl = round(entry + dist, decimals)
    else:
        raise ValueError(f"Invalid side: {side}")

    ok, r_mult, reason = check_one_to_one_tp_sl(normalized, entry, tp, sl, tick_tolerance=tick_size)
    if not ok or abs(r_mult - 1.0) > 1e-4:
        raise AssertionError(f"1:1 invariant failed: {reason} (R={r_mult})")
    return entry, tp, sl


def signal_trending_volume_breakout(snap: MarketSnapshot) -> Optional[str]:
    """LOCKED strategy: Trending Volume Breakout (Volume-Delta Surge + Orderbook Imbalance)."""
    if snap.spoof_wall_canceled:
        return None
    if snap.volume_change_pct >= 30.0:
        if snap.imbalance >= 0.25 and snap.volume_delta_ratio >= 0.22:
            return "LONG"
        if snap.imbalance <= -0.25 and snap.volume_delta_ratio <= -0.22:
            return "SHORT"
    return None


class TrendingBreakoutEngine:
    """Strict paper/demo engine locked to Trending Volume Breakout with 1:1 TP/SL."""

    def __init__(
        self,
        risk_config: Optional[RiskConfig] = None,
        stop_distance_bps: float = 40.0,
    ) -> None:
        enforce_paper_mode(exit_on_fail=True)
        self.risk_config = risk_config or RiskConfig()
        self.stop_distance_bps = stop_distance_bps

    def run_asset(
        self,
        spec: AssetSpec,
        snapshots: List[MarketSnapshot],
        session_filter_on: bool = True,
    ) -> Tuple[BacktestSummary, List[TradeRecord]]:
        enforce_paper_mode(exit_on_fail=True)
        cfg = RiskConfig(
            starting_equity=self.risk_config.starting_equity,
            max_daily_drawdown_pct=self.risk_config.max_daily_drawdown_pct,
            max_daily_drawdown_usd=self.risk_config.max_daily_drawdown_usd,
            max_risk_per_trade_pct=self.risk_config.max_risk_per_trade_pct,
            max_spread_bps=spec.max_spread_bps,
            min_l2_depth_usd=spec.min_l2_depth_usd,
            max_stale_seconds=self.risk_config.max_stale_seconds,
            max_consecutive_losses=self.risk_config.max_consecutive_losses,
            cooldown_bars=self.risk_config.cooldown_bars,
            max_open_positions=self.risk_config.max_open_positions,
            tick_tolerance=spec.tick_size,
            enforce_session_window=session_filter_on,
        )
        guardrails = RiskGuardrails(config=cfg)
        cost = ExecutionCostModel.from_asset(spec, stop_distance_bps=self.stop_distance_bps)
        trades: List[TradeRecord] = []
        open_pos: Optional[dict] = None
        trade_seq = 0

        for snap in snapshots:
            guardrails.tick_cooldown()

            # Existing open positions are ALWAYS allowed to resolve at TP/SL even outside session windows.
            if open_pos is not None:
                side = open_pos["side"]
                tp, sl = open_pos["tp"], open_pos["sl"]
                hit_tp = snap.mid_price >= tp if side == "LONG" else snap.mid_price <= tp
                hit_sl = snap.mid_price <= sl if side == "LONG" else snap.mid_price >= sl
                if hit_sl or hit_tp:
                    outcome = "SL" if hit_sl else "TP"
                    exit_px = sl if hit_sl else tp
                    tr = self._close_position(open_pos, snap, exit_px, outcome, cost)
                    trades.append(tr)
                    guardrails.record_trade_close(tr.net_pnl_usd)
                    open_pos = None
                    continue

            side = signal_trending_volume_breakout(snap)
            if side is None:
                continue

            entry, tp, sl = build_strict_1to1_order(
                side=side,
                entry_price=snap.mid_price,
                stop_distance_bps=self.stop_distance_bps,
                tick_size=spec.tick_size,
            )
            qty, risk_usd = guardrails.position_qty_for_risk(entry, sl)
            data_ts = snap.timestamp - (cfg.max_stale_seconds + 5.0) if snap.is_stale else snap.timestamp

            decision = guardrails.evaluate_entry(
                side=side,
                entry=entry,
                tp=tp,
                sl=sl,
                spread_bps=snap.spread_bps,
                l2_depth_usd=snap.total_depth_usd,
                data_timestamp=data_ts,
                now_timestamp=snap.timestamp,
                proposed_risk_usd=risk_usd,
                asset_class=spec.asset_class,
                tick_tolerance_override=spec.tick_size,
            )
            if not decision.allowed:
                continue

            trade_seq += 1
            guardrails.record_trade_open()
            open_pos = {
                "trade_id": trade_seq,
                "symbol": spec.symbol,
                "asset_class": spec.asset_class,
                "session_code": decision.session_code,
                "side": side,
                "entry_bar": snap.bar_index,
                "entry": entry,
                "tp": tp,
                "sl": sl,
                "qty": qty,
                "risk_usd": risk_usd,
                "entry_spread_bps": snap.spread_bps,
                "gross_r_multiple": decision.r_multiple,
            }

        if open_pos is not None and snapshots:
            last = snapshots[-1]
            tr = self._close_position(open_pos, last, last.mid_price, "EOD", cost)
            trades.append(tr)
            guardrails.record_trade_close(tr.net_pnl_usd)

        n = len(trades)
        wins = sum(1 for t in trades if t.net_pnl_usd > 0.0)
        losses = n - wins
        wr = (wins / n) * 100.0 if n > 0 else 0.0
        net_pnl = sum(t.net_pnl_usd for t in trades)
        exp_usd = net_pnl / n if n > 0 else 0.0
        gross_win = sum(t.net_pnl_usd for t in trades if t.net_pnl_usd > 0.0)
        gross_loss = abs(sum(t.net_pnl_usd for t in trades if t.net_pnl_usd < 0.0))
        pf = (gross_win / gross_loss) if gross_loss > 0 else (99.99 if gross_win > 0 else 0.0)

        return (
            BacktestSummary(
                group_label=spec.symbol,
                asset_class=spec.asset_class,
                session_filter_on=session_filter_on,
                trades=n,
                wins=wins,
                losses=losses,
                win_rate_pct=round(wr, 1),
                net_be_wr_pct=round(cost.net_breakeven_win_rate_pct(), 1),
                net_pnl_usd=round(net_pnl, 2),
                net_expectancy_usd=round(exp_usd, 2),
                profit_factor=round(pf, 2),
                max_drawdown_usd=round(guardrails.max_drawdown_usd, 2),
                max_drawdown_pct=round(guardrails.max_drawdown_pct(), 2),
                kill_switch_trips=guardrails.kill_switch_trips,
                guardrail_blocks=guardrails.total_blocks(),
                session_blocks=guardrails.session_blocks,
                block_breakdown=dict(guardrails.block_counts),
            ),
            trades,
        )

    def _close_position(
        self,
        pos: dict,
        snap: MarketSnapshot,
        exit_price: float,
        outcome: str,
        cost: ExecutionCostModel,
    ) -> TradeRecord:
        direction = 1.0 if pos["side"] == "LONG" else -1.0
        gross_pnl = direction * (exit_price - pos["entry"]) * pos["qty"]
        notional = pos["entry"] * pos["qty"]
        friction_bps = cost.round_trip_friction_bps(
            override_spread_bps=max(pos["entry_spread_bps"], snap.spread_bps)
        )
        friction_usd = notional * (friction_bps / 10000.0)
        net_pnl = gross_pnl - friction_usd
        net_r = net_pnl / pos["risk_usd"] if pos["risk_usd"] > 0 else 0.0

        return TradeRecord(
            trade_id=pos["trade_id"],
            symbol=pos["symbol"],
            asset_class=pos["asset_class"],
            session_code=pos["session_code"],
            side=pos["side"],
            entry_bar=pos["entry_bar"],
            exit_bar=snap.bar_index,
            entry_price=pos["entry"],
            tp_price=pos["tp"],
            sl_price=pos["sl"],
            exit_price=exit_price,
            qty=pos["qty"],
            risk_usd=pos["risk_usd"],
            gross_pnl_usd=round(gross_pnl, 4),
            fees_and_slippage_usd=round(friction_usd, 4),
            net_pnl_usd=round(net_pnl, 4),
            gross_r_multiple=pos["gross_r_multiple"],
            net_r_multiple=round(net_r, 4),
            outcome=outcome,
        )
