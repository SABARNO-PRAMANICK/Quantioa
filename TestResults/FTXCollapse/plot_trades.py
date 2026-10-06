import pandas as pd
import numpy as np
import json
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
from datetime import datetime

# 1. Load Run 18 data
df18 = pd.read_parquet("datasets/ftx_collapse/ftx_collapse_run_18.parquet")
raw_trades = df18[df18["trade_id"].notna() & (df18["trade_id"] != "")].dropna(subset=["realized_pnl_usd"]).copy()

# Load 1-minute historical price series for contextual subplot
with open("data/historical/ftx_collapse_BTC_USDT.json") as f:
    hist_raw = json.load(f)

# Slice historical data to the backtest window (14,400 candles)
hist_df = pd.DataFrame(hist_raw[:14400], columns=["timestamp_ms", "open", "high", "low", "close", "volume"])
hist_df["dt"] = pd.to_datetime(hist_df["timestamp_ms"], unit="ms")

# Clean trade table
trades_list = []
running_pnl = 0.0
initial_capital = 100000.0

for idx, (_, r) in enumerate(raw_trades.iterrows(), 1):
    pnl = float(r["realized_pnl_usd"])
    running_pnl += pnl
    holding_hrs = round(float(r["holding_duration_seconds"]) / 3600.0, 2)
    trades_list.append({
        "trade_num": idx,
        "trade_id": r["trade_id"],
        "timestamp_iso": r["timestamp_iso"],
        "side": r["side"],
        "entry_price": round(float(r["entry_price"]), 2),
        "exit_price": round(float(r["final_exit_price"]), 2),
        "quantity": float(r["quantity"]),
        "position_size_usd": round(float(r["entry_price"]) * float(r["quantity"]), 2),
        "realized_pnl": round(pnl, 2),
        "realized_pnl_pct": round(float(r["realized_pnl_pct"]), 2),
        "cumulative_pnl": round(running_pnl, 2),
        "portfolio_equity": round(initial_capital + running_pnl, 2),
        "status": r["status"],
        "exit_reason": r["exit_reason"],
        "holding_hours": holding_hrs,
    })

trades_df = pd.DataFrame(trades_list)
trades_df.to_csv("TestResults/FTXCollapse/trades.csv", index=False)
print(f"Exported {len(trades_df)} trades to TestResults/FTXCollapse/trades.csv")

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

fig, (ax_eq, ax_px) = plt.subplots(
    2, 1, figsize=(15, 10), dpi=300, sharex=False,
    gridspec_kw={"height_ratios": [1.4, 1.0], "hspace": 0.28}
)

# ── TOP SUBPLOT: Equity Progression & Shielded Vault Floor ──
x_trades = np.arange(1, len(trades_df) + 1)
equity_curve = [initial_capital] + trades_df["portfolio_equity"].tolist()
x_points = np.arange(0, len(trades_df) + 1)

# Stepped equity line
ax_eq.step(x_points, equity_curve, where="post", color=EMERALD, linewidth=2.8, label="Net Portfolio Equity", zorder=4)
ax_eq.fill_between(x_points, 98000, equity_curve, step="post", color=EMERALD, alpha=0.12, zorder=2)

# Initial Capital & Vault Floor lines
ax_eq.axhline(initial_capital, color="#64748b", linestyle="--", linewidth=1.4, alpha=0.8, label="Starting Capital Base ($100k)", zorder=3)
ax_eq.axhline(87409.0, color=INDIGO, linestyle="-.", linewidth=1.6, alpha=0.9, label="Shielded Vault Floor ($87,409)", zorder=3)

# Mark wins and losses
for _, row in trades_df.iterrows():
    t_num = row["trade_num"]
    eq_val = row["portfolio_equity"]
    pnl = row["realized_pnl"]
    if pnl > 0:
        ax_eq.scatter(t_num, eq_val, color=EMERALD, edgecolor="white", s=90, zorder=5, linewidth=1.2)
        if t_num == 3:  # Kingmaker Trade
            ax_eq.annotate(
                f"Trade #3 (The Kingmaker)\n+${pnl:,.2f} (+5.28%)\nEntry: $20,960 | Exit: $19,852\nHeld 38.2 Hours",
                xy=(t_num, eq_val),
                xytext=(t_num - 0.8, eq_val + 700),
                arrowprops=dict(arrowstyle="->", color=EMERALD, lw=1.8),
                fontsize=9.5, fontweight="bold", color=EMERALD,
                bbox=dict(boxstyle="round,pad=0.4", fc="#0b1b1a", ec=EMERALD, lw=1.2)
            )
        elif t_num == 4:
            ax_eq.annotate(
                f"Trade #4\n+${pnl:,.2f} (+3.32%)\nEntry: $18,383 | Exit: $17,772",
                xy=(t_num, eq_val),
                xytext=(t_num + 0.3, eq_val - 1200),
                arrowprops=dict(arrowstyle="->", color=EMERALD, lw=1.5),
                fontsize=9, color=EMERALD,
                bbox=dict(boxstyle="round,pad=0.35", fc="#0b1b1a", ec=EMERALD, lw=1.0)
            )
    else:
        ax_eq.scatter(t_num, eq_val, color=ROSE, edgecolor="white", marker="X", s=80, zorder=5, linewidth=1.0)
        if t_num == 2:
            ax_eq.annotate(
                f"Trade #2: -${abs(pnl):,.2f}",
                xy=(t_num, eq_val),
                xytext=(t_num - 0.7, eq_val - 500),
                arrowprops=dict(arrowstyle="->", color=ROSE, lw=1.2),
                fontsize=8.5, color=ROSE,
                bbox=dict(boxstyle="round,pad=0.3", fc="#1f1118", ec=ROSE, lw=0.8)
            )

# Peak and Final Equity annotations
peak_val = max(equity_curve)
final_val = equity_curve[-1]
ax_eq.scatter(len(trades_df), final_val, color=AMBER, marker="D", s=130, zorder=6, label=f"Final Equity: ${final_val:,.2f} (+2.72%)")

ax_eq.set_title("Quantioa Multi-Agent Hivemind — FTX Liquidity Collapse (Nov 2022)\nRealized Portfolio Equity Progression & Shielded Vault Floor", fontsize=15, fontweight="bold", pad=14, color=TEXT_COLOR)
ax_eq.set_ylabel("Portfolio Equity (USD)", fontsize=11, fontweight="bold")
ax_eq.set_xlabel("Sequential Round-Trip Executions", fontsize=11)
ax_eq.set_xticks(x_points)
ax_eq.set_xticklabels(["Start"] + [f"T-{i}" for i in range(1, len(trades_df) + 1)])
ax_eq.yaxis.set_major_formatter(ticker.FuncFormatter(lambda v, p: f"${int(v):,}"))
ax_eq.grid(True, color=GRID_COLOR, linestyle="--", linewidth=0.6, alpha=0.7)
ax_eq.set_ylim(86000, 104500)

leg = ax_eq.legend(loc="lower left", frameon=True, fontsize=9.5)
leg.get_frame().set_facecolor(PANEL_COLOR)
leg.get_frame().set_edgecolor("#334155")

# ── BOTTOM SUBPLOT: Bitcoin Market Trajectory & Trade Execution Context ──
px_x = np.arange(len(hist_df))
ax_px.plot(px_x, hist_df["close"], color=CYAN, linewidth=1.6, label="BTC/USDT 1-Min Close (Hyperliquid)", zorder=3)
ax_px.fill_between(px_x, hist_df["close"].min() - 200, hist_df["close"], color=CYAN, alpha=0.08, zorder=2)

# Annotate macro catalyst milestones
# Nov 6 12:00 UTC (CZ tweet) ~ candle 7920
ax_px.axvline(7920, color=AMBER, linestyle=":", linewidth=1.5, alpha=0.9)
ax_px.text(7920 + 80, 21200, "CZ Tweets FTT Liquidation\n(Bank Run Begins)", color=AMBER, fontsize=8.5, fontweight="bold",
           bbox=dict(boxstyle="round,pad=0.25", fc="#1c160b", ec=AMBER, lw=0.8))

# Nov 8 16:00 UTC (FTX halts withdrawals) ~ candle 11040
ax_px.axvline(11040, color=ROSE, linestyle=":", linewidth=1.5, alpha=0.9)
ax_px.text(11040 + 80, 20300, "FTX Halts Withdrawals\n(Systemic Contagion)", color=ROSE, fontsize=8.5, fontweight="bold",
           bbox=dict(boxstyle="round,pad=0.25", fc="#200d14", ec=ROSE, lw=0.8))

# Benchmark drop note
btc_start = hist_df["close"].iloc[0]
btc_min = hist_df["close"].min()
btc_drop_pct = ((btc_min - btc_start) / btc_start) * 100

ax_px.set_title("Underlying Asset Dynamics (BTC/USDT: -25.4% Liquidation Cascade)", fontsize=13, fontweight="bold", pad=10, color=TEXT_COLOR)
ax_px.set_ylabel("Bitcoin Price (USD)", fontsize=11, fontweight="bold")
ax_px.set_xlabel("Elapsed Candles (1-Minute Resolution — Nov 1 to Nov 11, 2022)", fontsize=11)
ax_px.yaxis.set_major_formatter(ticker.FuncFormatter(lambda v, p: f"${int(v):,}"))
ax_px.grid(True, color=GRID_COLOR, linestyle="--", linewidth=0.6, alpha=0.7)

# Day tick labels on bottom axis
day_ticks = [0, 2880, 5760, 8640, 11520, 14400]
day_labels = ["Nov 01", "Nov 03", "Nov 05", "Nov 07", "Nov 09", "Nov 11"]
ax_px.set_xticks(day_ticks)
ax_px.set_xticklabels(day_labels)

leg_px = ax_px.legend(loc="lower left", frameon=True, fontsize=9.5)
leg_px.get_frame().set_facecolor(PANEL_COLOR)
leg_px.get_frame().set_edgecolor("#334155")

# Save high-res chart
plt.tight_layout()
chart_path = "TestResults/FTXCollapse/chart.png"
plt.savefig(chart_path, bbox_inches="tight")
print(f"Chart successfully saved to {chart_path}")
