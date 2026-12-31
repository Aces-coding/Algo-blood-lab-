"""
Multi-asset universe & honest round-trip friction profiles (strict 1:1 R:R).

At strict 1:1 gross R:R (TP distance == SL distance == R bps),
round-trip friction `f` bps raises the net break-even win rate to:
    BE_WR = 0.5 + f / (2 * R)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class AssetSpec:
    """Configuration for a single paper-traded instrument."""

    symbol: str
    asset_class: str  # "stocks" | "forex" | "crypto"
    default_price: float
    tick_size: float
    spread_bps: float
    slippage_bps_per_side: float
    entry_fee_bps: float
    exit_fee_bps: float
    min_l2_depth_usd: float
    max_spread_bps: float
    yahoo_symbol: str = ""
    coinbase_product: str = ""

    def round_trip_friction_bps(self) -> float:
        return (
            self.spread_bps
            + (2.0 * self.slippage_bps_per_side)
            + self.entry_fee_bps
            + self.exit_fee_bps
        )

    def net_breakeven_wr_pct(self, stop_distance_bps: float = 40.0) -> float:
        f = self.round_trip_friction_bps()
        return min(100.0, (0.5 + f / (2.0 * max(1e-9, stop_distance_bps))) * 100.0)


STOCK_ASSETS: Tuple[AssetSpec, ...] = (
    AssetSpec("SPY", "stocks", 590.00, 0.01, 0.4, 0.3, 0.0, 0.0, 50_000.0, 6.0, yahoo_symbol="SPY"),
    AssetSpec("QQQ", "stocks", 520.00, 0.01, 0.5, 0.4, 0.0, 0.0, 50_000.0, 6.0, yahoo_symbol="QQQ"),
    AssetSpec("NVDA", "stocks", 140.00, 0.01, 0.9, 0.5, 0.0, 0.0, 40_000.0, 8.0, yahoo_symbol="NVDA"),
    AssetSpec("AAPL", "stocks", 250.00, 0.01, 0.7, 0.4, 0.0, 0.0, 45_000.0, 7.0, yahoo_symbol="AAPL"),
    AssetSpec("TSLA", "stocks", 420.00, 0.01, 1.4, 0.8, 0.0, 0.0, 35_000.0, 10.0, yahoo_symbol="TSLA"),
)

FOREX_ASSETS: Tuple[AssetSpec, ...] = (
    AssetSpec("EURUSD", "forex", 1.0450, 0.0001, 0.8, 0.3, 0.3, 0.3, 50_000.0, 5.0, yahoo_symbol="EURUSD=X"),
    AssetSpec("GBPUSD", "forex", 1.2550, 0.0001, 1.1, 0.4, 0.3, 0.3, 45_000.0, 6.0, yahoo_symbol="GBPUSD=X"),
    AssetSpec("USDJPY", "forex", 157.20, 0.01, 1.0, 0.4, 0.3, 0.3, 45_000.0, 6.0, yahoo_symbol="USDJPY=X"),
    AssetSpec("GBPJPY", "forex", 197.30, 0.01, 1.8, 0.6, 0.3, 0.3, 35_000.0, 8.0, yahoo_symbol="GBPJPY=X"),
    AssetSpec("AUDUSD", "forex", 0.6230, 0.0001, 1.2, 0.4, 0.3, 0.3, 40_000.0, 6.5, yahoo_symbol="AUDUSD=X"),
)

CRYPTO_ASSETS: Tuple[AssetSpec, ...] = (
    AssetSpec("BTC-USD", "crypto", 92000.00, 0.01, 2.0, 1.0, 6.0, 6.0, 25_000.0, 12.0, coinbase_product="BTC-USD"),
    AssetSpec("ETH-USD", "crypto", 3350.00, 0.01, 2.5, 1.2, 6.0, 6.0, 25_000.0, 14.0, coinbase_product="ETH-USD"),
    AssetSpec("SOL-USD", "crypto", 190.00, 0.01, 3.5, 1.8, 6.0, 6.0, 20_000.0, 16.0, coinbase_product="SOL-USD"),
)

ALL_ASSETS: Tuple[AssetSpec, ...] = STOCK_ASSETS + FOREX_ASSETS + CRYPTO_ASSETS
ASSET_MAP: Dict[str, AssetSpec] = {a.symbol: a for a in ALL_ASSETS}
ASSETS_BY_CLASS: Dict[str, List[AssetSpec]] = {
    "stocks": list(STOCK_ASSETS),
    "forex": list(FOREX_ASSETS),
    "crypto": list(CRYPTO_ASSETS),
}


def class_average_friction_summary(stop_distance_bps: float = 40.0) -> List[Dict[str, object]]:
    """Return honest average friction and net break-even WR per asset class."""
    summary: List[Dict[str, object]] = []
    for cls_name in ("stocks", "forex", "crypto"):
        items = ASSETS_BY_CLASS[cls_name]
        avg_spread = sum(a.spread_bps for a in items) / len(items)
        avg_slip = sum(a.slippage_bps_per_side * 2.0 for a in items) / len(items)
        avg_fees = sum(a.entry_fee_bps + a.exit_fee_bps for a in items) / len(items)
        avg_fric = sum(a.round_trip_friction_bps() for a in items) / len(items)
        avg_be = sum(a.net_breakeven_wr_pct(stop_distance_bps) for a in items) / len(items)
        eligible = "NYC Open" if cls_name == "stocks" else "Tokyo, London, NYC Opens"
        summary.append(
            {
                "asset_class": cls_name,
                "symbols": [a.symbol for a in items],
                "eligible_windows": eligible,
                "avg_spread_bps": round(avg_spread, 2),
                "avg_slippage_rt_bps": round(avg_slip, 2),
                "avg_fees_rt_bps": round(avg_fees, 2),
                "avg_friction_bps": round(avg_fric, 2),
                "net_be_wr_pct": round(avg_be, 1),
            }
        )
    return summary
