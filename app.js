"use strict";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function fmtSignedUsd(val) {
  const n = Number(val || 0);
  return n >= 0 ? `+$${n.toFixed(2)}` : `-$${Math.abs(n).toFixed(2)}`;
}

async function apiFetch(url, options) {
  const resp = await fetch(url, options || {});
  const data = await resp.json().catch(() => ({ ok: false, error: "invalid_response" }));
  return { status: resp.status, data };
}

function setPill(id, text, cls) {
  const node = document.getElementById(id);
  node.textContent = text;
  node.className = "pill" + (cls ? " " + cls : "");
}

function showLogin(visible) {
  document.getElementById("loginCard").classList.toggle("hidden", !visible);
  document.getElementById("mainApp").classList.toggle("hidden", visible);
}

function renderKalshiMeta(k) {
  const host = document.getElementById("kalshiMeta");
  const items = [
    ["Environment", String(k.kalshi_env || "demo").toUpperCase()],
    ["API Host", k.api_base_host || "demo-api.kalshi.co"],
    ["Public Feed", k.public_reachable ? "Reachable" : "Offline Fallback"],
    ["Signed Creds", (k.key_id_configured && k.private_key_configured) ? "Configured" : "Not Set"],
    ["Crypto Lib", k.cryptography_available ? "Installed" : "Missing"],
    ["Demo Balance", k.demo_balance_usd !== null && k.demo_balance_usd !== undefined ? `$${Number(k.demo_balance_usd).toFixed(2)}` : "N/A"],
  ];
  const nodes = items.map(([label, val]) => {
    const box = el("div", "kv-item");
    box.appendChild(el("div", "kv-label", label));
    box.appendChild(el("div", "kv-val", val));
    return box;
  });
  host.replaceChildren(...nodes);

  if (k.state === "connected") {
    setPill("kalshiStatePill", "CONNECTED", "pill-ok");
  } else if (k.state === "demo_unconfigured") {
    setPill("kalshiStatePill", "DEMO UNCONFIGURED", "pill-warn");
  } else {
    setPill("kalshiStatePill", "ERROR", "pill-err");
  }
}

function buildTable(headers, rows) {
  const table = el("table");
  const thead = el("thead");
  const htr = el("tr");
  headers.forEach((h) => htr.appendChild(el("th", h.num ? "num" : "", h.label)));
  thead.appendChild(htr);
  table.appendChild(thead);

  const tbody = el("tbody");
  rows.forEach((cells) => {
    const tr = el("tr");
    cells.forEach((c) => {
      if (typeof c === "object" && c !== null && c.nodeType) {
        const td = el("td");
        td.appendChild(c);
        tr.appendChild(td);
      } else if (typeof c === "object" && c !== null) {
        tr.appendChild(el("td", c.cls || "", c.text));
      } else {
        tr.appendChild(el("td", "", c));
      }
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  return table;
}

function renderFrictionTable(frictionRows) {
  const wrap = document.getElementById("frictionWrap");
  const headers = [
    { label: "Asset Class" },
    { label: "Symbols" },
    { label: "Eligible Windows" },
    { label: "Friction (RT)", num: true },
    { label: "Net BE WR (1:1)", num: true },
  ];
  const rows = frictionRows.map((r) => [
    r.asset_class.toUpperCase(),
    (r.symbols || []).join(", "),
    r.eligible_windows,
    { text: `${Number(r.avg_friction_bps).toFixed(2)} bps`, cls: "num" },
    { text: `${Number(r.net_be_wr_pct).toFixed(1)}%`, cls: "num" },
  ]);
  const title = el("p", "muted small", "Per-Asset-Class Net Break-Even Win Rate (Gross 1:1 = 50.0%)");
  wrap.replaceChildren(title, buildTable(headers, rows));
}

function renderBacktestResults(results) {
  const wrap = document.getElementById("backtestWrap");
  const headers = [
    { label: "Asset Class / Session" },
    { label: "Trades", num: true },
    { label: "Win Rate", num: true },
    { label: "Net BE", num: true },
    { label: "Net PnL", num: true },
    { label: "Avg PF", num: true },
    { label: "Max DD", num: true },
    { label: "KS Trips", num: true },
    { label: "Session Blocks", num: true },
  ];
  const rows = results.map((r) => [
    r.group_label,
    { text: r.trades, cls: "num" },
    { text: `${Number(r.win_rate_pct).toFixed(1)}%`, cls: "num" },
    { text: `${Number(r.net_be_wr_pct).toFixed(1)}%`, cls: "num" },
    { text: fmtSignedUsd(r.net_pnl_usd), cls: "num " + (r.net_pnl_usd >= 0 ? "pos" : "neg") },
    { text: Number(r.profit_factor).toFixed(2), cls: "num" },
    { text: `$${Number(r.max_drawdown_usd).toFixed(2)} (${Number(r.max_drawdown_pct).toFixed(1)}%)`, cls: "num" },
    { text: r.kill_switch_trips, cls: "num" },
    { text: r.session_blocks, cls: "num" },
  ]);
  const title = el("p", "muted small", "Trending Volume Breakout — Session Filter Comparison");
  wrap.replaceChildren(title, buildTable(headers, rows));
}

function renderMarkets(payload) {
  document.getElementById("marketsSourceLabel").textContent = payload.source || "unknown";
  const wrap = document.getElementById("marketsWrap");
  const headers = [
    { label: "Ticker" },
    { label: "Title" },
    { label: "Yes Bid", num: true },
    { label: "Yes Ask", num: true },
    { label: "Spread", num: true },
    { label: "Volume", num: true },
    { label: "Action" },
  ];
  const rows = (payload.markets || []).map((m) => {
    const btn = el("button", "btn btn-secondary btn-sm", "Score Signal (Paper Only)");
    btn.type = "button";
    btn.addEventListener("click", () => scoreMarket(m));
    return [
      m.ticker,
      m.title.length > 48 ? m.title.slice(0, 48) + "..." : m.title,
      { text: `${m.yes_bid}c`, cls: "num" },
      { text: `${m.yes_ask}c`, cls: "num" },
      { text: `${m.spread_cents}c`, cls: "num" },
      { text: m.volume, cls: "num" },
      btn,
    ];
  });
  wrap.replaceChildren(buildTable(headers, rows));
}

async function scoreMarket(m) {
  const box = document.getElementById("scoreBox");
  box.classList.remove("hidden");
  box.textContent = `Scoring ${m.ticker} (read-only paper preview)...`;
  const { data } = await apiFetch("/api/kalshi/paper-check", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ticker: m.ticker,
      yes_bid: m.yes_bid,
      yes_ask: m.yes_ask,
      volume: m.volume,
    }),
  });
  if (!data.ok || !data.score) {
    box.textContent = `Could not score market: ${data.error || "unknown_error"}`;
    return;
  }
  const s = data.score;
  const line1 = el("div", "", `${s.ticker} · ${s.suggested_side} · Entry ${s.entry_cents}c | TP ${s.tp_cents}c | SL ${s.sl_cents}c (Strict ${s.strict_1to1_r}:1)`);
  const line2 = el("div", "muted", `Guardrail: ${s.guardrail_allowed ? "ALLOWED (paper preview)" : "BLOCKED (" + s.guardrail_reason + ")"} · Spread ${s.spread_cents}c (${s.spread_bps} bps) · Order Placed: NO (read-only)`);
  box.replaceChildren(line1, line2);
}

async function loadStatus() {
  const { status, data } = await apiFetch("/api/status");
  if (status === 401) {
    document.getElementById("authBadge").textContent = "LOCKED";
    showLogin(true);
    return false;
  }
  if (!data.ok) return false;

  showLogin(false);
  document.getElementById("authBadge").textContent = data.auth_enabled ? "PASSWORD LOCK" : "OPEN DEMO";
  document.getElementById("sessionStatusText").textContent = data.session_status || "";
  if ((data.session_status || "").includes("ACTIVE:")) {
    setPill("sessionPill", "OPEN", "pill-ok");
  } else {
    setPill("sessionPill", "CLOSED", "pill-warn");
  }
  renderKalshiMeta(data.kalshi || {});
  return true;
}

async function loadMarkets() {
  const { status, data } = await apiFetch("/api/kalshi/markets?limit=10");
  if (status === 200 && data.ok) {
    renderMarkets(data);
  }
}

async function runBacktest() {
  const errEl = document.getElementById("backtestError");
  errEl.textContent = "";
  const days = Number(document.getElementById("daysInput").value || 3);
  const stopBps = Number(document.getElementById("stopBpsInput").value || 40);
  const sessionFilter = document.getElementById("sessionFilterSelect").value;
  const btn = document.getElementById("runBacktestBtn");
  btn.disabled = true;
  btn.textContent = "Running...";
  try {
    const { data } = await apiFetch("/api/backtest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ days, stop_bps: stopBps, session_filter: sessionFilter }),
    });
    if (!data.ok) {
      errEl.textContent = data.error || "Backtest failed";
      return;
    }
    renderFrictionTable(data.friction || []);
    renderBacktestResults(data.results || []);
  } finally {
    btn.disabled = false;
    btn.textContent = "Run Backtest";
  }
}

document.getElementById("loginBtn").addEventListener("click", async () => {
  const pw = document.getElementById("loginPassword").value;
  const { data } = await apiFetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: pw }),
  });
  if (!data.ok) {
    document.getElementById("loginError").textContent = "Invalid password.";
    return;
  }
  document.getElementById("loginError").textContent = "";
  const ok = await loadStatus();
  if (ok) {
    await loadMarkets();
    await runBacktest();
  }
});

document.getElementById("runBacktestBtn").addEventListener("click", runBacktest);
document.getElementById("refreshKalshiBtn").addEventListener("click", async () => {
  await loadStatus();
  await loadMarkets();
});

(async () => {
  const ok = await loadStatus();
  if (ok) {
    await loadMarkets();
    await runBacktest();
  }
})();
