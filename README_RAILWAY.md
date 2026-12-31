# Aces Algo Lab v3 — Railway-Ready Paper + Kalshi Demo Dashboard

Flat, repo-ready deployment package for GitHub repo **`Aces-coding/Algo-blood-lab-`** with hard paper/demo safety locks, DST-aware NYC/London/Tokyo market-open session filtering, strict 1:1 TP/SL Trending Volume Breakout backtesting, and optional **read-only Kalshi Demo API** connectivity.

> **Hard Safety Locks:** Refuses to start (or serve API requests) unless **`TRADING_ENV=paper`** AND **`KALSHI_ENV=demo`**. Non-demo Kalshi hosts are blocked unconditionally. No real-money orders are ever placed.

---

## Railway Deployment (2 Minutes)

1. Push the unzipped **flat root files** to `Aces-coding/Algo-blood-lab-`.
2. In Railway → **New Project** → **Deploy from GitHub Repo** → select `Aces-coding/Algo-blood-lab-`.
3. Add these **Variables** in Railway:
   - `TRADING_ENV=paper` *(required hard lock)*
   - `KALSHI_ENV=demo` *(required hard lock)*
   - `KALSHI_API_BASE=https://demo-api.kalshi.co/trade-api/v2` *(optional, default)*
   - `KALSHI_API_KEY_ID` *(optional — for signed Demo balance reads)*
   - `KALSHI_PRIVATE_KEY_PEM` *(optional — RSA private key PEM for Demo reads)*
   - `DASH_PASSWORD` *(optional — locks dashboard behind PBKDF2-SHA256 + HttpOnly cookie)*
4. Railway automatically reads `Procfile`, `railway.json` (`/api/health`), `runtime.txt` (`python-3.12`), and `requirements.txt` (`cryptography`).

## Local Windows PowerShell Run

```powershell
Expand-Archive blood_orderbook_algo_lab_v3_railway.zip -DestinationPath .\Algo-blood-lab-
cd .\Algo-blood-lab-
python -m pip install -r requirements.txt   # optional: only needed for signed Kalshi Demo reads
python server.py
# Open http://127.0.0.1:8080
```

## API Endpoints

- `GET /api/health` — Railway healthcheck (`ok`, `mode: "paper"`, `kalshi_env: "demo"`)
- `GET /api/status` — Live Eastern Time session countdown + Kalshi Demo connection state
- `POST /api/backtest` — Validated multi-asset ON vs. OFF backtest (`days`: 1–7, `stop_bps`: 10–200)
- `GET /api/kalshi/status` — Safe boolean config check (zero secret values exposed)
- `GET /api/kalshi/markets` — Read-only Demo market tickers & spreads
- `POST /api/kalshi/paper-check` — Read-only 1:1 TP/SL signal preview (never places orders)

## Reference Module

`blood_algo/orderbook_guard.blood` remains an **experimental pre-alpha reference** (Blood `v0.0.19–v0.0.25`, NOT compiled or cleared for live trading).
