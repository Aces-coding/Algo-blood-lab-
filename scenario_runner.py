"""
Multi-asset Trending Volume Breakout session-window stress test (strictly paper/demo).

Usage:
  python3 scenario_runner.py
  python3 scenario_runner.py --days 5 --stop-bps 40
  python3 scenario_runner.py --status
  python3 scenario_runner.py --live-paper BTC-USD
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from typing import Dict, List

from algo_engine import BacktestSummary, LOCKED_STRATEGY_MODE, TrendingBreakoutEngine
from assets_config import ALL_ASSETS, ASSETS_BY_CLASS, class_average_friction_summary
from live_orderbook_collector import collect_live_snapshot, generate_24h_trending_breakout_series
from risk_guardrails import RiskConfig, enforce_paper_mode
from session_filter import describe_session_status


def _fmt_signed_usd(value: float) -> str:
    return f"+${value:.2f}" if value >= 0 else f"-${abs(value):.2f}"


def aggregate_class_summaries(summaries: List[BacktestSummary], label: str, asset_class: str, session_on: bool) -> BacktestSummary:
    trades = sum(s.trades for s in summaries)
    wins = sum(s.wins for s in summaries)
    losses = sum(s.losses for s in summaries)
    wr = (wins / trades) * 100.0 if trades > 0 else 0.0
    net_be = sum(s.net_be_wr_pct for s in summaries) / len(summaries) if summaries else 50.0
    net_pnl = sum(s.net_pnl_usd for s in summaries)
    exp = net_pnl / trades if trades > 0 else 0.0
    avg_pf = sum(s.profit_factor for s in summaries if s.trades > 0) / max(1, sum(1 for s in summaries if s.trades > 0))
    max_dd = max((s.max_drawdown_usd for s in summaries), default=0.0)
    max_dd_pct = max((s.max_drawdown_pct for s in summaries), default=0.0)
    ks_trips = sum(s.kill_switch_trips for s in summaries)
    g_blocks = sum(s.guardrail_blocks for s in summaries)
    s_blocks = sum(s.session_blocks for s in summaries)
    return BacktestSummary(
        group_label=label,
        asset_class=asset_class,
        session_filter_on=session_on,
        trades=trades,
        wins=wins,
        losses=losses,
        win_rate_pct=round(wr, 1),
        net_be_wr_pct=round(net_be, 1),
        net_pnl_usd=round(net_pnl, 2),
        net_expectancy_usd=round(exp, 2),
        profit_factor=round(avg_pf, 2),
        max_drawdown_usd=round(max_dd, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        kill_switch_trips=ks_trips,
        guardrail_blocks=g_blocks,
        session_blocks=s_blocks,
    )


def run_multi_asset_comparison(days: int = 3, stop_bps: float = 40.0, seed: int = 42) -> List[BacktestSummary]:
    enforce_paper_mode(exit_on_fail=True)
    engine = TrendingBreakoutEngine(risk_config=RiskConfig(), stop_distance_bps=stop_bps)
    class_labels = {
        "stocks": "Stocks (NYC Open)",
        "forex": "Forex (Tokyo/London/NYC)",
        "crypto": "Crypto (Tokyo/London/NYC)",
    }

    rows: List[BacktestSummary] = []
    for cls_idx, cls_name in enumerate(("stocks", "forex", "crypto")):
        assets = ASSETS_BY_CLASS[cls_name]
        for session_on in (True, False):
            per_asset: List[BacktestSummary] = []
            for a_idx, spec in enumerate(assets):
                series = generate_24h_trending_breakout_series(
                    spec, num_days=days, step_minutes=5, seed=seed + cls_idx * 100 + a_idx * 13
                )
                summary, _ = engine.run_asset(spec, series, session_filter_on=session_on)
                per_asset.append(summary)
            tag = "ON" if session_on else "OFF"
            label = f"{class_labels[cls_name]} — Session {tag}"
            rows.append(aggregate_class_summaries(per_asset, label, cls_name, session_on))
    return rows


def format_friction_table(stop_bps: float) -> str:
    lines = [
        "| Asset Class | Symbols | Eligible Windows | Avg Spread | Slippage (RT) | Fees (RT) | Total Friction | Net BE WR (1:1) |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in class_average_friction_summary(stop_bps):
        lines.append(
            f"| {row['asset_class'].capitalize()} | {', '.join(row['symbols'])} | {row['eligible_windows']} | "
            f"{row['avg_spread_bps']:.2f} bps | {row['avg_slippage_rt_bps']:.2f} bps | "
            f"{row['avg_fees_rt_bps']:.2f} bps | {row['avg_friction_bps']:.2f} bps | **{row['net_be_wr_pct']:.1f}%** |"
        )
    return "\n".join(lines)


def format_comparison_table(rows: List[BacktestSummary]) -> str:
    lines = [
        "| Asset Class / Session Filter | Trades | Win Rate | Net BE WR | Net PnL | Avg PF | Max Drawdown (Worst Asset) | Kill-Switch Trips | Session Blocks |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        lines.append(
            f"| {r.group_label} | {r.trades} | {r.win_rate_pct:.1f}% | {r.net_be_wr_pct:.1f}% | "
            f"{_fmt_signed_usd(r.net_pnl_usd)} | {r.profit_factor:.2f} | "
            f"${r.max_drawdown_usd:.2f} ({r.max_drawdown_pct:.1f}%) | {r.kill_switch_trips} | {r.session_blocks} |"
        )
    return "\n".join(lines)


def main() -> None:
    enforce_paper_mode(exit_on_fail=True)

    parser = argparse.ArgumentParser(description="Multi-asset Trending Volume Breakout session-window lab (paper only).")
    parser.add_argument("--days", type=int, default=3, help="Weekday sessions to simulate (default: 3).")
    parser.add_argument("--stop-bps", type=float, default=40.0, help="Strict 1:1 TP/SL distance in bps (default: 40).")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed (default: 42).")
    parser.add_argument("--status", action="store_true", help="Print current session window status in Eastern Time.")
    parser.add_argument("--live-paper", metavar="SYMBOL", help="Fetch one read-only public quote/orderbook snapshot.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args()

    if args.status:
        print(describe_session_status())
        return

    if args.live_paper:
        snap = collect_live_snapshot(args.live_paper.upper())
        print(describe_session_status())
        print(json.dumps(asdict(snap), indent=2))
        return

    rows = run_multi_asset_comparison(days=args.days, stop_bps=args.stop_bps, seed=args.seed)
    if args.json:
        print(json.dumps({"status": describe_session_status(), "results": [asdict(r) for r in rows]}, indent=2))
        return

    print("=== Blood Orderbook Algo Lab v2 — STRICT PAPER/DEMO MODE ===")
    print(f"Strategy LOCKED: {LOCKED_STRATEGY_MODE} | Strict 1:1 TP/SL ({args.stop_bps:.0f} bps) | Days: {args.days}")
    print(describe_session_status())
    print()
    print("### Honest Per-Asset-Class Net Break-Even Win Rate (Gross 1:1 BE = 50.0%)")
    print(format_friction_table(args.stop_bps))
    print()
    print("### Session Filter ON vs. OFF Backtest Comparison")
    print(format_comparison_table(rows))
    print()
    print("Note: Educational paper/demo simulation only — NOT financial advice.")


if __name__ == "__main__":
    main()
