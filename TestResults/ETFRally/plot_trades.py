import json
from datetime import datetime
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import pandas as pd

# 1. Load Run 8 data
df = pd.read_parquet("datasets/etf_rally/etf_rally_run_8.parquet")
raw_trades = df[df["trade_id"].notna() & (df["trade_id"] != "")].dropna(subset=["realized_pnl_usd"]).copy()

# Load 1-minute historical price series for contextual subplot
with open("data/historical/etf_rally_BTC_USDT.json") as f:
    hist_raw = json.load(f)

# Downsample historical data to 15-minute bars for smooth high-res plotting (149k points -> ~10k points)
hist_df = pd.DataFrame(hist_raw, columns=["timestamp_ms", "open", "high", "low", "close", "volume"])
hist_df["dt"] = pd.to_datetime(hist_df["timestamp_ms"], unit="ms")
hist_df.set_index("dt", inplace=True)
hist_15m = hist_df.resample("15min").agg({
    "open": "first",
    "high": "max",
    "low": "min",
    "close": "last",
    "volume": "sum"
}).dropna().reset_index()

# Clean trade table
trades_list = []
running_pnl = 0.0
initial_capital = 100000.0

for idx, (_, r) in enumerate(raw_trades.iterrows(), 1):
    pnl = float(r["realized_pnl_usd"])
    running_pnl += pnl
    holding_hrs = round(float(r["holding_duration_seconds"]) / 3600.0, 2)
    entry_px = round(float(r["entry_price"]), 2)
    exit_px = round(float(r["final_exit_price"]), 2)
    qty = float(r["quantity"]) if r["quantity"] else round(float(r["position_size_usd"]) / entry_px, 4)
    trades_list.append({
        "trade_num": idx,
        "trade_id": r["trade_id"],
        "timestamp_iso": r["timestamp_iso"],
        "side": r["side"],
        "entry_price": entry_px,
        "exit_price": exit_px,
        "quantity": qty,
        "position_size_usd": round(float(r["position_size_usd"]), 2) if r["position_size_usd"] else round(entry_px * qty, 2),
        "realized_pnl": round(pnl, 2),
        "realized_pnl_pct": round(float(r["realized_pnl_pct"]), 2),
        "cumulative_pnl": round(running_pnl, 2),
        "portfolio_equity": round(initial_capital + running_pnl, 2),
        "status": r["status"],
        "exit_reason": r["exit_reason"],
        "holding_hours": holding_hrs,
    })

trades_df = pd.DataFrame(trades_list)
trades_df.to_csv("TestResults/ETFRally/trades.csv", index=False)
print(f"Exported {len(trades_df)} trades to TestResults/ETFRally/trades.csv")

# 2. Build high-resolution Dark Theme Chart
BG_COLOR = "#070a13"
PANEL_COLOR = "#0d1322"
GRID_COLOR = "#1b253b"
TEXT_COLOR = "#f3f4f6"
MUTED_TEXT = "#94a3b8"
EMERALD = "#10b981"
ROSE = "#f43f5e"
INDIGO = "#6366f1"
AMBER = "#f59e0b"
CYAN = "#06b6d4"

plt.rcParams.update({
    "figure.facecolor": BG_COLOR,
    "axes.facecolor": PANEL_COLOR,
    "axes.edgecolor": "#1e293b",
    "axes.labelcolor": TEXT_COLOR,
    "xtick.color": MUTED_TEXT,
    "ytick.color": MUTED_TEXT,
    "text.color": TEXT_COLOR,
    "font.family": "sans-serif",
})

fig = plt.figure(figsize=(16, 11), dpi=300)
gs = fig.add_gridspec(3, 1, height_ratios=[1.5, 1.1, 0.8], hspace=0.28)
ax_eq = fig.add_subplot(gs[0])
ax_px = fig.add_subplot(gs[1])
ax_bar = fig.add_subplot(gs[2])

# ── TOP SUBPLOT: Equity Progression & Shielded Vault Floor ──
x_points = np.arange(0, len(trades_df) + 1)
equity_curve = [initial_capital] + trades_df["portfolio_equity"].tolist()

ax_eq.step(x_points, equity_curve, where="post", color=EMERALD, linewidth=2.8, label="Portfolio Net Equity ($)", zorder=4)
ax_eq.fill_between(x_points, 98000, equity_curve, step="post", color=EMERALD, alpha=0.12, zorder=2)

# Starting Capital & Vault Floor lines
ax_eq.axhline(initial_capital, color="#64748b", linestyle="--", linewidth=1.4, alpha=0.8, label="Starting Capital Base ($100k)", zorder=3)
ax_eq.axhline(102691.0, color=INDIGO, linestyle="-.", linewidth=1.6, alpha=0.9, label="Shielded Vault Floor ($102,691)", zorder=3)

# Mark key milestone trades on Equity Curve
for _, row in trades_df.iterrows():
    t_num = row["trade_num"]
    eq_val = row["portfolio_equity"]
    pnl = row["realized_pnl"]
    if pnl > 0:
        ax_eq.scatter(t_num, eq_val, color=EMERALD, edgecolor="white", s=65, zorder=5, linewidth=1.0)
    else:
        ax_eq.scatter(t_num, eq_val, color=ROSE, edgecolor="white", s=50, zorder=5, linewidth=0.8)

# Annotate Kingmaker Trades
# T-8: +$7,521
t8_eq = trades_df.loc[trades_df["trade_id"] == "T-8", "portfolio_equity"].values[0]
ax_eq.annotate(
    "T-8: +$7,521 (+12.7%)\nBreakout Surge ($29.6k → $33.3k)",
    xy=(8, t8_eq), xytext=(5, t8_eq + 3500),
    arrowprops=dict(facecolor=CYAN, edgecolor=CYAN, arrowstyle="->", lw=1.5),
    fontsize=9.5, fontweight="bold", color="#e0f2fe",
    bbox=dict(boxstyle="round,pad=0.4", facecolor="#0e2a47", edgecolor=CYAN, alpha=0.9)
)

# T-18: +$8,546
t18_eq = trades_df.loc[trades_df["trade_id"] == "T-18", "portfolio_equity"].values[0]
ax_eq.annotate(
    "T-18: +$8,546 (+11.5%)\nMonster Runner ($37.2k → $41.5k)",
    xy=(18, t18_eq), xytext=(12, t18_eq + 3200),
    arrowprops=dict(facecolor=AMBER, edgecolor=AMBER, arrowstyle="->", lw=1.5),
    fontsize=9.5, fontweight="bold", color="#fef3c7",
    bbox=dict(boxstyle="round,pad=0.4", facecolor="#451a03", edgecolor=AMBER, alpha=0.9)
)

# Peak Equity Annotation at T-20 ($128,488)
t20_eq = trades_df.loc[trades_df["trade_id"] == "T-20", "portfolio_equity"].values[0]
ax_eq.annotate(
    "Peak Equity: $128,489 (+28.5%)\nAt Trade T-20 ($43.5k)",
    xy=(20, t20_eq), xytext=(22, t20_eq + 1800),
    arrowprops=dict(facecolor="#f59e0b", edgecolor="#f59e0b", arrowstyle="->", lw=1.5),
    fontsize=9.5, fontweight="bold", color="#fef08a",
    bbox=dict(boxstyle="round,pad=0.4", facecolor="#1e1b4b", edgecolor="#a855f7", alpha=0.9)
)

# T-29: +$5,661
t29_eq = trades_df.loc[trades_df["trade_id"] == "T-29", "portfolio_equity"].values[0]
ax_eq.annotate(
    "T-29: +$5,661 (+6.7%)\nSecondary Leg ($42k → $44.8k)",
    xy=(29, t29_eq), xytext=(25, t29_eq + 2500),
    arrowprops=dict(facecolor=EMERALD, edgecolor=EMERALD, arrowstyle="->", lw=1.4),
    fontsize=9, fontweight="bold", color="#d1fae5",
    bbox=dict(boxstyle="round,pad=0.4", facecolor="#064e3b", edgecolor=EMERALD, alpha=0.9)
)

ax_eq.set_title("QUANTIOA INSTITUTIONAL PERFORMANCE — BITCOIN SPOT ETF APPROVAL BULL REGIME", fontsize=14, fontweight="bold", pad=12, color=TEXT_COLOR)
ax_eq.set_ylabel("Portfolio Equity ($)", fontsize=11, fontweight="bold")
ax_eq.yaxis.set_major_formatter(ticker.StrMethodFormatter("${x:,.0f}"))
ax_eq.set_xlim(-0.5, len(trades_df) + 1.5)
ax_eq.set_ylim(97000, 132000)
ax_eq.grid(True, color=GRID_COLOR, linestyle=":", alpha=0.6)
ax_eq.legend(loc="upper left", framealpha=0.85, facecolor=PANEL_COLOR, edgecolor="#334155", fontsize=9.5)

# Metrics callout box
stats_text = (
    "STRATEGY METRICS (OCT '23 – JAN '24)\n"
    "───────────────────────────────────\n"
    "Starting Capital:     $100,000.00\n"
    "Peak Portfolio Equity: $128,488.63 (+28.49%)\n"
    "Final Net Equity:      $121,448.16 (+21.45%)\n"
    "Shielded Vault Floor:  $102,691.00 (Protected)\n"
    "Profits Swept to Vault:+$17,691.00\n"
    "Total Completed Trades: 36 (19W / 17L)\n"
    "Win Rate:              52.8%\n"
    "Profit Factor:         1.92x\n"
    "Payoff Ratio:          1.72x\n"
    "Average Winner:       +$2,353.79 (+4.37%)\n"
    "Average Loser:        -$1,369.05 (-1.78%)\n"
    "Avg Winner Hold Time:  75.3 Hours\n"
    "Avg Loser Hold Time:   26.5 Hours\n"
    "Closed Trade Max DD:   -7.39% (Peak-to-Trough)"
)
ax_eq.text(
    0.985, 0.05, stats_text, transform=ax_eq.transAxes,
    fontsize=8.5, family="monospace", verticalalignment="bottom", horizontalalignment="right",
    bbox=dict(boxstyle="round,pad=0.6", facecolor="#050811", edgecolor="#334155", alpha=0.92)
)

# ── MIDDLE SUBPLOT: BTC Benchmark Price Action & Entry Points ──
ax_px.plot(hist_15m["dt"], hist_15m["close"], color="#cbd5e1", linewidth=1.4, alpha=0.85, label="BTC/USDT Spot Price ($)")
ax_px.fill_between(hist_15m["dt"], hist_15m["close"].min() * 0.98, hist_15m["close"], color="#38bdf8", alpha=0.06)

# Overlay trade entry timestamps
trade_times = pd.to_datetime(trades_df["timestamp_iso"])
trade_entries = trades_df["entry_price"].values
trade_pnls = trades_df["realized_pnl"].values

for t_dt, t_px, t_pnl in zip(trade_times, trade_entries, trade_pnls):
    c = EMERALD if t_pnl > 0 else ROSE
    ax_px.scatter(t_dt, t_px, color=c, edgecolor="white", s=55, zorder=5, linewidth=0.8)

ax_px.set_ylabel("BTC/USDT ($)", fontsize=11, fontweight="bold")
ax_px.yaxis.set_major_formatter(ticker.StrMethodFormatter("${x:,.0f}"))
ax_px.grid(True, color=GRID_COLOR, linestyle=":", alpha=0.6)
ax_px.legend(loc="upper left", framealpha=0.85, facecolor=PANEL_COLOR, edgecolor="#334155", fontsize=9.5)
ax_px.set_title("BTC/USDT Structural Expansion ($27k → $48k) & Execution Distribution", fontsize=11, fontweight="bold", pad=6)

# ── BOTTOM SUBPLOT: Per-Trade P&L Distribution ──
bar_colors = [EMERALD if p > 0 else ROSE for p in trades_df["realized_pnl"]]
ax_bar.bar(trades_df["trade_num"], trades_df["realized_pnl"], color=bar_colors, width=0.65, edgecolor="#0f172a", linewidth=0.6, zorder=3)
ax_bar.axhline(0, color="#64748b", linewidth=1.0, linestyle="-")
ax_bar.set_xlabel("Completed Trade Execution (#)", fontsize=11, fontweight="bold")
ax_bar.set_ylabel("Realized P&L ($)", fontsize=11, fontweight="bold")
ax_bar.yaxis.set_major_formatter(ticker.StrMethodFormatter("${x:,.0f}"))
ax_bar.set_xlim(-0.5, len(trades_df) + 1.5)
ax_bar.grid(True, color=GRID_COLOR, linestyle=":", alpha=0.5)

# Watermark
fig.text(0.98, 0.015, "Quantioa Institutional Research · Hyperliquid L1 Execution Engine", fontsize=8.5, color="#64748b", ha="right", style="italic")

plt.savefig("TestResults/ETFRally/chart.png", dpi=300, bbox_inches="tight")
print("Saved high-res performance chart to TestResults/ETFRally/chart.png")
