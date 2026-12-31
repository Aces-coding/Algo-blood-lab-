# Blood Orderbook Algo Lab v2 — Multi-Asset Session-Window Edition (Paper/Demo Only)

A beginner-friendly, **100% pure Python stdlib** trading lab locked to **Trending Volume Breakout** with **strict 1:1 Take-Profit / Stop-Loss (`|TP - entry| == |entry - SL|`)**, **DST-aware global market-open session filtering**, and multi-asset friction realism across **Stocks**, **Forex**, and **Crypto**.

> **Disclaimer:** Educational paper/demo research only — **NOT financial advice**. No real orders are ever placed. `TRADING_ENV=live` triggers an immediate hard exit. `blood_algo/orderbook_guard.blood` is an **experimental pre-alpha reference** (Blood v0.0.19–v0.0.25, NOT compiled or cleared for live trading).

---

## Locked Strategy & Session Rules

1. **Strategy:** Locked exclusively to **`trending_volume_breakout`** (Volume-Delta Surge + Orderbook Imbalance) with strict **1:1 TP/SL**.
2. **DST-Aware Market-Open Windows (`session_filter.py`):**
   - **NYC Open (`09:30–11:00 America/New_York`):** Stocks, Forex & Crypto eligible.
   - **UK / London Open (`08:00–10:00 Europe/London`):** Forex & Crypto eligible (**US Stocks blocked**).
   - **Asian / Tokyo Open (`09:00–11:00 Asia/Tokyo`):** Forex & Crypto eligible (**US Stocks blocked**).
   - Outside those 3 windows: **ALL new entries blocked** (`OUTSIDE_SESSION_WINDOW`). Open paper positions still resolve at TP/SL.
   - Includes automatic Windows fallback DST logic if system `tzdata` is missing.

---

## Quick Start (Windows PowerShell)

```powershell
# 1. Unzip and enter the folder
Expand-Archive blood_orderbook_algo_lab_v2.zip -DestinationPath .\blood_orderbook_algo_lab_v2
cd .\blood_orderbook_algo_lab_v2

# 2. Check current active session (or countdown to next open) in Eastern Time
python scenario_runner.py --status

# 3. Compile check + automated unit tests (10/10 tests)
python -m py_compile *.py
python test_algo_lab.py

# 4. Run full Stocks vs. Forex vs. Crypto (Session ON vs. OFF) comparison
python scenario_runner.py --days 3 --stop-bps 40

# 5. Fetch one read-only public snapshot (Coinbase L2 for crypto; Yahoo quote for stocks/forex)
python scenario_runner.py --live-paper BTC-USD
python scenario_runner.py --live-paper SPY
python scenario_runner.py --live-paper EURUSD
```

---

## Verified Per-Asset-Class Net Break-Even Math (Strict 1:1, 40 bps Stop)

Gross 1:1 break-even is `50.0%`. Round-trip friction $f$ shifts net break-even to $0.5 + \frac{f}{2R}$:

| Asset Class | Symbols | Eligible Windows | Avg Spread | Slippage (RT) | Fees (RT) | Total Friction | Net BE WR (1:1) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Stocks | SPY, QQQ, NVDA, AAPL, TSLA | NYC Open | 0.78 bps | 0.96 bps | 0.00 bps | 1.74 bps | **52.2%** |
| Forex | EURUSD, GBPUSD, USDJPY, GBPJPY, AUDUSD | Tokyo, London, NYC Opens | 1.18 bps | 0.84 bps | 0.60 bps | 2.62 bps | **53.3%** |
| Crypto | BTC-USD, ETH-USD, SOL-USD | Tokyo, London, NYC Opens | 2.67 bps | 2.67 bps | 12.00 bps | 17.33 bps | **71.7%** |

---

## Verified Backtest Results (`--days 3 --stop-bps 40 --seed 42`)

| Asset Class / Session Filter | Trades | Win Rate | Net BE WR | Net PnL | Avg PF | Max Drawdown (Worst Asset) | Kill-Switch Trips | Session Blocks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stocks (NYC Open) — Session ON | 56 | 64.3% | 52.2% | +$67.43 | 2.03 | $14.09 (2.8%) | 0 | 4039 |
| Stocks (NYC Open) — Session OFF | 46 | 34.8% | 52.2% | -$80.92 | 0.23 | $33.04 (6.4%) | 5 | 0 |
| Forex (Tokyo/London/NYC) — Session ON | 187 | 59.9% | 53.3% | +$123.15 | 1.35 | $35.87 (6.7%) | 1 | 3307 |
| Forex (Tokyo/London/NYC) — Session OFF | 316 | 58.5% | 53.3% | +$148.65 | 1.20 | $43.28 (7.7%) | 1 | 0 |
| Crypto (Tokyo/London/NYC) — Session ON | 45 | 62.2% | 71.7% | -$50.75 | 0.44 | $32.31 (6.2%) | 3 | 1994 |
| Crypto (Tokyo/London/NYC) — Session OFF | 31 | 54.8% | 71.7% | -$56.47 | 0.39 | $24.36 (4.8%) | 3 | 0 |

---

## Flat Repo Structure

- `session_filter.py` — DST-aware NYC/London/Tokyo window guard + Eastern Time status countdown.
- `assets_config.py` — Stocks (`SPY`, `QQQ`, `NVDA`, `AAPL`, `TSLA`), Forex (`EURUSD`, `GBPUSD`, `USDJPY`, `GBPJPY`, `AUDUSD`), and Crypto (`BTC-USD`, `ETH-USD`, `SOL-USD`) friction & break-even profiles.
- `live_orderbook_collector.py` — Read-only public Coinbase L2 / OKX perp / Yahoo Finance fetchers with offline fallback + 24-hour multi-session replay generator.
- `algo_engine.py` — Locked `trending_volume_breakout` engine with strict 1:1 TP/SL builder and asset-class cost accounting.
- `risk_guardrails.py` — Hard paper lock, session guard, 1:1 TP/SL invariant, daily kill-switch (`-3%` / `-$15`), max risk/trade (`1%`), spread/depth/stale-data (`>10s`), cooldown, and max open positions (`1`).
- `scenario_runner.py` — CLI runner (`--status`, `--live-paper SYMBOL`, `--days`, `--stop-bps`, `--json`).
- `test_algo_lab.py` — Automated `unittest` suite (10 tests covering DST, exact minute boundaries, stock blocking, `TRADING_ENV=live` rejection, 1:1 invariant, guardrails, and secret/IP scan).
- `blood_algo/orderbook_guard.blood` — Experimental Blood v0.0.19–v0.0.25 pre-alpha reference sketch with pure session & 1:1 guards.
- `.env.example`, `.gitignore`, `requirements.txt`.
