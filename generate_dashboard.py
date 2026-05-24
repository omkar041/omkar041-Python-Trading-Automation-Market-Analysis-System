# ─────────────────────────────────────────────────────────────────────────────
#  generate_dashboard.py  —  Build a visual HTML dashboard from trades.csv
#
#  Usage:
#      python generate_dashboard.py
#
#  Reads trades.csv, computes stats, and writes a fully self-contained
#  dashboard.html that you can open in any browser. No backend needed —
#  data is baked into the HTML at generation time. Re-run this script
#  whenever you want fresh numbers.
# ─────────────────────────────────────────────────────────────────────────────

import csv
import json
import os
from collections import defaultdict
from datetime import datetime

TRADES_FILE = "trades.csv"
OUTPUT_FILE = "dashboard.html"


# ─── DATA LOADING ────────────────────────────────────────────────────────────

def load_trades():
    if not os.path.exists(TRADES_FILE):
        return []

    trades = []
    with open(TRADES_FILE, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                trades.append({
                    "date"              : row["date"],
                    "day"               : row.get("day", ""),
                    "entry_time"        : row["entry_time"],
                    "exit_time"         : row["exit_time"],
                    "symbol"            : row["symbol"],
                    "signal"            : row["signal"],
                    "entry_price"       : float(row["entry_price"]),
                    "exit_price"        : float(row["exit_price"]),
                    "quantity"          : int(row["quantity"]),
                    "buying_power"      : float(row["buying_power"]),
                    "gross_pnl"         : float(row["gross_pnl"]),
                    "max_profit_reached": float(row.get("max_profit_reached") or row["gross_pnl"]),
                    "exit_reason"       : row["exit_reason"],
                })
            except (KeyError, ValueError):
                # Skip malformed rows (e.g. missing fields from old schema)
                continue
    return trades


def _parse_date(s):
    """dd-mm-yyyy → datetime — used only for stable sorting."""
    return datetime.strptime(s, "%d-%m-%Y")


# ─── STATS COMPUTATION ───────────────────────────────────────────────────────

def compute_stats(trades):
    if not trades:
        return {"has_data": False}

    sorted_trades = sorted(
        trades,
        key=lambda t: (_parse_date(t["date"]), t["entry_time"])
    )

    wins   = [t for t in trades if t["gross_pnl"] > 0]
    losses = [t for t in trades if t["gross_pnl"] <= 0]

    total_pnl = round(sum(t["gross_pnl"] for t in trades), 2)
    win_rate  = round((len(wins) / len(trades)) * 100, 1) if trades else 0.0

    # "Profit left on table" = how much we gave back vs. peak unrealized P&L.
    # Most useful on losing trades (we were up and reversed). For winners
    # exited at target, max_profit_reached ≈ gross_pnl so contribution is ~0.
    profit_left_total = round(
        sum(max(0, t["max_profit_reached"] - t["gross_pnl"]) for t in trades), 2
    )

    # Cumulative P&L (sequence of running totals, in chronological order)
    cum_running = 0.0
    cum_series  = []
    for t in sorted_trades:
        cum_running += t["gross_pnl"]
        cum_series.append({
            "label": f"{t['date']} {t['symbol']}",
            "value": round(cum_running, 2),
        })

    # Per-day P&L
    daily = defaultdict(float)
    for t in trades:
        daily[t["date"]] += t["gross_pnl"]
    daily_series = [
        {"date": d, "pnl": round(p, 2)}
        for d, p in sorted(daily.items(), key=lambda x: _parse_date(x[0]))
    ]

    # Day-of-week breakdown
    dow_pnl   = defaultdict(float)
    dow_count = defaultdict(int)
    for t in trades:
        d = t.get("day") or ""
        if d:
            dow_pnl[d]   += t["gross_pnl"]
            dow_count[d] += 1
    # Order Mon..Sun for consistent display
    dow_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    dow_series = [
        {"day": d, "pnl": round(dow_pnl[d], 2), "count": dow_count[d]}
        for d in dow_order if d in dow_pnl
    ]

    # LONG vs SHORT
    direction = {"LONG": {"pnl": 0.0, "count": 0}, "SHORT": {"pnl": 0.0, "count": 0}}
    for t in trades:
        s = t["signal"]
        if s in direction:
            direction[s]["pnl"]   += t["gross_pnl"]
            direction[s]["count"] += 1
    direction["LONG"]["pnl"]  = round(direction["LONG"]["pnl"], 2)
    direction["SHORT"]["pnl"] = round(direction["SHORT"]["pnl"], 2)

    # Exit reasons
    reason_count = defaultdict(int)
    reason_pnl   = defaultdict(float)
    for t in trades:
        r = t["exit_reason"]
        reason_count[r] += 1
        reason_pnl[r]   += t["gross_pnl"]
    exit_reasons = [
        {"reason": r, "count": c, "pnl": round(reason_pnl[r], 2)}
        for r, c in sorted(reason_count.items(), key=lambda x: -x[1])
    ]

    return {
        "has_data"            : True,
        "total_trades"        : len(trades),
        "total_pnl"           : total_pnl,
        "wins"                : len(wins),
        "losses"              : len(losses),
        "win_rate"            : win_rate,
        "avg_win"             : round(sum(t["gross_pnl"] for t in wins) / len(wins), 2) if wins else 0,
        "avg_loss"            : round(sum(t["gross_pnl"] for t in losses) / len(losses), 2) if losses else 0,
        "best_trade"          : max(trades, key=lambda t: t["gross_pnl"]),
        "worst_trade"         : min(trades, key=lambda t: t["gross_pnl"]),
        "profit_left_on_table": profit_left_total,
        "cum_series"          : cum_series,
        "daily_series"        : daily_series,
        "dow_series"          : dow_series,
        "direction"           : direction,
        "exit_reasons"        : exit_reasons,
        "trades"              : sorted_trades,
    }


# ─── HTML TEMPLATE ───────────────────────────────────────────────────────────
# Built as a regular string so CSS '{}' and JS '${}' don't fight Python's
# f-string parser. We replace `__PLACEHOLDER__` markers afterwards.

_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Dhan Volatility Algo — Dashboard</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, "Segoe UI", Roboto, sans-serif;
    background: #0f172a;
    color: #f1f5f9;
    padding: 24px;
    min-height: 100vh;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 24px;
    padding-bottom: 16px;
    border-bottom: 1px solid #1e293b;
  }
  h1 { font-size: 24px; font-weight: 700; }
  h1 span { color: #38bdf8; }
  .updated { color: #94a3b8; font-size: 13px; }

  section { margin-bottom: 32px; }
  h2 {
    font-size: 16px;
    font-weight: 600;
    margin-bottom: 12px;
    color: #cbd5e1;
    text-transform: uppercase;
    letter-spacing: 0.5px;
  }

  /* KPI cards */
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 16px;
  }
  .card {
    background: #1e293b;
    padding: 20px;
    border-radius: 12px;
    border: 1px solid #334155;
    transition: transform 0.15s;
  }
  .card:hover { transform: translateY(-2px); border-color: #475569; }
  .card .label {
    display: block;
    color: #94a3b8;
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    margin-bottom: 8px;
  }
  .card .value {
    font-size: 26px;
    font-weight: 700;
    line-height: 1.2;
  }
  .card .sub {
    display: block;
    color: #64748b;
    font-size: 12px;
    margin-top: 6px;
  }
  .positive { color: #10b981; }
  .negative { color: #ef4444; }
  .neutral  { color: #f59e0b; }

  /* Charts grid */
  .charts-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
    gap: 16px;
  }
  .chart-card {
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 12px;
    padding: 20px;
  }
  .chart-card canvas {
    max-height: 280px;
  }

  /* Table */
  .table-wrap {
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 12px;
    overflow: hidden;
  }
  .table-scroll {
    max-height: 480px;
    overflow-y: auto;
  }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  thead {
    background: #0f172a;
    position: sticky;
    top: 0;
  }
  th, td {
    padding: 10px 14px;
    text-align: left;
    border-bottom: 1px solid #334155;
    white-space: nowrap;
  }
  th {
    font-weight: 600;
    color: #94a3b8;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
  }
  td { color: #e2e8f0; }
  tbody tr:hover { background: #243042; }

  .pill {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 600;
  }
  .pill.long  { background: #064e3b; color: #6ee7b7; }
  .pill.short { background: #4c1d95; color: #c4b5fd; }
  .pill.target { background: #064e3b; color: #6ee7b7; }
  .pill.sl    { background: #7f1d1d; color: #fecaca; }
  .pill.trail { background: #78350f; color: #fde68a; }
  .pill.time  { background: #1e3a8a; color: #bfdbfe; }

  .empty {
    text-align: center;
    padding: 80px 20px;
    color: #64748b;
  }
  .empty h2 { font-size: 22px; margin-bottom: 12px; color: #f1f5f9; }
</style>
</head>
<body>

<header>
  <h1>📊 Dhan Volatility Algo <span>— Dashboard</span></h1>
  <span class="updated">Last updated: __LAST_UPDATED__</span>
</header>

<div id="content"></div>

<script>
const DATA = __DATA_JSON__;

function fmt(n) {
  if (n === null || n === undefined || isNaN(n)) return "—";
  const sign = n >= 0 ? "+" : "";
  return sign + "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
}
function cls(n) { return n > 0 ? "positive" : (n < 0 ? "negative" : "neutral"); }
function pillClass(reason) {
  const r = (reason || "").toLowerCase();
  if (r.includes("target")) return "target";
  if (r.includes("trail"))  return "trail";
  if (r.includes("sl"))     return "sl";
  if (r.includes("time"))   return "time";
  return "";
}

if (!DATA.has_data) {
  document.getElementById("content").innerHTML = `
    <div class="empty">
      <h2>No trades yet</h2>
      <p>Once your algo writes to trades.csv, re-run<br>
         <code>python generate_dashboard.py</code><br>
         to refresh this dashboard.</p>
    </div>`;
} else {
  renderDashboard();
}

function renderDashboard() {
  const root = document.getElementById("content");

  // ── KPI cards ──────────────────────────────────────────────────────────
  const totalPnl = DATA.total_pnl;
  const best = DATA.best_trade;
  const worst = DATA.worst_trade;

  root.innerHTML = `
    <section>
      <h2>Key Metrics</h2>
      <div class="kpi-grid">
        <div class="card">
          <span class="label">Net P&L</span>
          <span class="value ${cls(totalPnl)}">${fmt(totalPnl)}</span>
          <span class="sub">across ${DATA.total_trades} trade(s)</span>
        </div>
        <div class="card">
          <span class="label">Win Rate</span>
          <span class="value">${DATA.win_rate}%</span>
          <span class="sub">${DATA.wins}W / ${DATA.losses}L</span>
        </div>
        <div class="card">
          <span class="label">Avg Win</span>
          <span class="value positive">${fmt(DATA.avg_win)}</span>
          <span class="sub">per winning trade</span>
        </div>
        <div class="card">
          <span class="label">Avg Loss</span>
          <span class="value negative">${fmt(DATA.avg_loss)}</span>
          <span class="sub">per losing trade</span>
        </div>
        <div class="card">
          <span class="label">Best Trade</span>
          <span class="value positive">${fmt(best.gross_pnl)}</span>
          <span class="sub">${best.symbol} ${best.signal} · ${best.date}</span>
        </div>
        <div class="card">
          <span class="label">Worst Trade</span>
          <span class="value negative">${fmt(worst.gross_pnl)}</span>
          <span class="sub">${worst.symbol} ${worst.signal} · ${worst.date}</span>
        </div>
        <div class="card">
          <span class="label">Profit Left on Table</span>
          <span class="value neutral">${fmt(DATA.profit_left_on_table)}</span>
          <span class="sub">peak − realized, sum across all trades</span>
        </div>
      </div>
    </section>

    <section>
      <h2>Performance</h2>
      <div class="charts-grid">
        <div class="chart-card"><canvas id="cumChart"></canvas></div>
        <div class="chart-card"><canvas id="dailyChart"></canvas></div>
      </div>
    </section>

    <section>
      <h2>Breakdowns</h2>
      <div class="charts-grid">
        <div class="chart-card"><canvas id="winLossChart"></canvas></div>
        <div class="chart-card"><canvas id="dowChart"></canvas></div>
        <div class="chart-card"><canvas id="dirChart"></canvas></div>
        <div class="chart-card"><canvas id="reasonChart"></canvas></div>
      </div>
    </section>

    <section>
      <h2>All Trades</h2>
      <div class="table-wrap"><div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Date</th><th>Day</th><th>Entry</th><th>Exit</th>
              <th>Symbol</th><th>Dir</th>
              <th>Entry ₹</th><th>Exit ₹</th><th>Qty</th>
              <th>P&L</th><th>Peak</th><th>Reason</th>
            </tr>
          </thead>
          <tbody id="tradesBody"></tbody>
        </table>
      </div></div>
    </section>
  `;

  // ── Charts ─────────────────────────────────────────────────────────────
  Chart.defaults.color = "#cbd5e1";
  Chart.defaults.borderColor = "#334155";
  Chart.defaults.font.family = "-apple-system, 'Segoe UI', Roboto, sans-serif";

  // 1) Cumulative P&L
  new Chart(document.getElementById("cumChart"), {
    type: "line",
    data: {
      labels: DATA.cum_series.map(p => p.label),
      datasets: [{
        label: "Cumulative P&L",
        data: DATA.cum_series.map(p => p.value),
        borderColor: "#38bdf8",
        backgroundColor: "rgba(56, 189, 248, 0.15)",
        fill: true,
        tension: 0.25,
        pointRadius: 3,
      }]
    },
    options: {
      responsive: true,
      plugins: { title: { display: true, text: "Cumulative P&L" } },
      scales: { x: { ticks: { maxRotation: 45, minRotation: 45, font: { size: 10 } } } }
    }
  });

  // 2) Daily P&L
  const dailyColors = DATA.daily_series.map(d => d.pnl >= 0 ? "#10b981" : "#ef4444");
  new Chart(document.getElementById("dailyChart"), {
    type: "bar",
    data: {
      labels: DATA.daily_series.map(d => d.date),
      datasets: [{
        label: "Daily P&L",
        data: DATA.daily_series.map(d => d.pnl),
        backgroundColor: dailyColors,
      }]
    },
    options: {
      responsive: true,
      plugins: { title: { display: true, text: "Daily P&L" }, legend: { display: false } }
    }
  });

  // 3) Win / Loss donut
  new Chart(document.getElementById("winLossChart"), {
    type: "doughnut",
    data: {
      labels: ["Wins", "Losses"],
      datasets: [{
        data: [DATA.wins, DATA.losses],
        backgroundColor: ["#10b981", "#ef4444"],
        borderWidth: 0,
      }]
    },
    options: {
      responsive: true,
      plugins: { title: { display: true, text: "Win / Loss" } }
    }
  });

  // 4) Day-of-week
  const dowColors = DATA.dow_series.map(d => d.pnl >= 0 ? "#10b981" : "#ef4444");
  new Chart(document.getElementById("dowChart"), {
    type: "bar",
    data: {
      labels: DATA.dow_series.map(d => `${d.day} (${d.count})`),
      datasets: [{
        label: "P&L by Weekday",
        data: DATA.dow_series.map(d => d.pnl),
        backgroundColor: dowColors,
      }]
    },
    options: {
      responsive: true,
      plugins: { title: { display: true, text: "P&L by Day of Week" }, legend: { display: false } }
    }
  });

  // 5) Direction
  new Chart(document.getElementById("dirChart"), {
    type: "bar",
    data: {
      labels: ["LONG", "SHORT"],
      datasets: [{
        label: "P&L by Direction",
        data: [DATA.direction.LONG.pnl, DATA.direction.SHORT.pnl],
        backgroundColor: [
          DATA.direction.LONG.pnl  >= 0 ? "#10b981" : "#ef4444",
          DATA.direction.SHORT.pnl >= 0 ? "#10b981" : "#ef4444",
        ],
      }]
    },
    options: {
      responsive: true,
      plugins: { title: { display: true, text: "P&L by Direction (LONG vs SHORT)" }, legend: { display: false } }
    }
  });

  // 6) Exit reasons
  new Chart(document.getElementById("reasonChart"), {
    type: "doughnut",
    data: {
      labels: DATA.exit_reasons.map(r => `${r.reason} (${r.count})`),
      datasets: [{
        data: DATA.exit_reasons.map(r => r.count),
        backgroundColor: ["#10b981", "#ef4444", "#f59e0b", "#3b82f6", "#a855f7"],
        borderWidth: 0,
      }]
    },
    options: {
      responsive: true,
      plugins: { title: { display: true, text: "Exit Reasons" } }
    }
  });

  // ── Trade table ────────────────────────────────────────────────────────
  const tbody = document.getElementById("tradesBody");
  // Render newest-first so the most recent trades are at the top.
  const rowsHtml = DATA.trades.slice().reverse().map(t => {
    const dirCls = t.signal.toLowerCase();
    const reasonCls = pillClass(t.exit_reason);
    return `
      <tr>
        <td>${t.date}</td>
        <td>${t.day || "—"}</td>
        <td>${t.entry_time}</td>
        <td>${t.exit_time}</td>
        <td><strong>${t.symbol}</strong></td>
        <td><span class="pill ${dirCls}">${t.signal}</span></td>
        <td>${t.entry_price}</td>
        <td>${t.exit_price}</td>
        <td>${t.quantity}</td>
        <td class="${cls(t.gross_pnl)}"><strong>${fmt(t.gross_pnl)}</strong></td>
        <td>${fmt(t.max_profit_reached)}</td>
        <td><span class="pill ${reasonCls}">${t.exit_reason}</span></td>
      </tr>`;
  }).join("");
  tbody.innerHTML = rowsHtml;
}
</script>

</body>
</html>
"""


def render_html(stats):
    data_json = json.dumps(stats, default=str)
    last_updated = datetime.now().strftime("%d %b %Y, %H:%M:%S")

    return (
        _HTML_TEMPLATE
        .replace("__LAST_UPDATED__", last_updated)
        .replace("__DATA_JSON__", data_json)
    )


# ─── ENTRY POINT ─────────────────────────────────────────────────────────────

def main():
    trades = load_trades()
    stats  = compute_stats(trades)
    html   = render_html(stats)

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(html)

    abs_path = os.path.abspath(OUTPUT_FILE).replace("\\", "/")
    # Plain ASCII output — Windows default console codepage (cp1252) chokes
    # on unicode like ✅, but the HTML file itself is UTF-8 and renders fine.
    print(f"[OK] Dashboard generated: {OUTPUT_FILE}")
    print(f"     Trades loaded     : {len(trades)}")
    if stats.get("has_data"):
        print(f"     Net P&L           : Rs.{stats['total_pnl']:+.2f}")
        print(f"     Win rate          : {stats['win_rate']}%")
    print(f"     Open in browser   : file:///{abs_path}")


if __name__ == "__main__":
    main()
