"""
Quantioa — Aug 2025 Extreme Bull Scenario: Trade-by-Trade Equity Curve
Generates a premium dark-aesthetic chart matching the TestResults format.
"""

import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import csv
import os

# ─── Trade Data ─────────────────────────────────────────────────────────────────
# The 2.447% run: 2 trades, 100% win rate, 0% drawdown
trades = [
    {"trade_num": 1, "side": "LONG", "entry_price": 24663, "exit_price": 24836, "pnl": 188707, "exit_type": "TRAILING_STOP"},
    {"trade_num": 2, "side": "LONG", "entry_price": 24862, "exit_price": 25069, "pnl": 227247, "exit_type": "END_OF_DATA"},
]

INITIAL_CAPITAL = 10_000_000

# Build equity curve: [start, after_trade1, after_trade2]
portfolio_values = [INITIAL_CAPITAL]
current_val = INITIAL_CAPITAL
for t in trades:
    current_val += t["pnl"]
    portfolio_values.append(current_val)

x = np.arange(len(portfolio_values))
y = np.array(portfolio_values)

max_idx = np.argmax(y)
max_val = y[max_idx]
final_val = y[-1]
max_pct = ((max_val - INITIAL_CAPITAL) / INITIAL_CAPITAL) * 100
final_pct = ((final_val - INITIAL_CAPITAL) / INITIAL_CAPITAL) * 100

# ─── Price action data for the dual-axis chart ──────────────────────────────────
# Key price levels from the Extreme Bull 1 (Aug 2025) dataset
# Simulated price path from NIFTY futures data (3750 ticks, 3-minute candles)
price_milestones = {
    "Open": 24719.50,
    "Trade 1 Entry": 24663.00,
    "Dip Low": 24344.00,
    "Trade 1 Exit (Stop)": 24836.00,
    "Trade 2 Entry": 24862.00,
    "Session High": 25147.00,
    "Trade 2 Exit (EOD)": 25069.70,
}

# ─── Plot Aesthetic Setup ────────────────────────────────────────────────────────
BG_COLOR = "#0b0f19"
GRID_COLOR = "#1f2937"
TEXT_COLOR = "#f3f4f6"
LINE_COLOR = "#10b981"      # Green for bull run
FILL_COLOR = "#10b981"
REF_COLOR = "#ef4444"
ACCENT_GOLD = "#f59e0b"
ENTRY_COLOR = "#3b82f6"     # Blue for entries
EXIT_COLOR = "#f59e0b"      # Gold for exits

plt.rcParams.update({
    "figure.facecolor": BG_COLOR,
    "axes.facecolor": BG_COLOR,
    "axes.edgecolor": "#374151",
    "axes.labelcolor": TEXT_COLOR,
    "xtick.color": TEXT_COLOR,
    "ytick.color": TEXT_COLOR,
    "text.color": TEXT_COLOR,
    "font.family": "sans-serif",
})

fig, ax = plt.subplots(figsize=(14, 7), dpi=300)

# ─── Main Equity Curve ──────────────────────────────────────────────────────────
ax.plot(x, y, color=LINE_COLOR, linewidth=3.0, zorder=3, label="Live Equity Curve")
ax.scatter(x, y, color="white", edgecolors=LINE_COLOR, s=80, zorder=4, linewidths=2)

# Area fill
ax.fill_between(x, INITIAL_CAPITAL - 30000, y, color=FILL_COLOR, alpha=0.12, zorder=2)

# Initial Capital Reference
ax.axhline(INITIAL_CAPITAL, color=REF_COLOR, linestyle="--", linewidth=1.5, alpha=0.7, zorder=1, label="Initial Capital (₹1,00,00,000)")

# ─── Trade Annotations ──────────────────────────────────────────────────────────
# Trade 1
ax.annotate(
    f"Trade 1: LONG ₹24,663→₹24,836\n+₹1,88,707 (+1.89%)",
    xy=(1, portfolio_values[1]),
    xytext=(0.3, portfolio_values[1] + 80000),
    fontsize=9,
    color=ENTRY_COLOR,
    fontweight="bold",
    arrowprops=dict(arrowstyle="->", color=ENTRY_COLOR, lw=1.5),
    bbox=dict(boxstyle="round,pad=0.4", facecolor="#111827", edgecolor=ENTRY_COLOR, alpha=0.9),
    zorder=6,
)

# Trade 2
ax.annotate(
    f"Trade 2: LONG ₹24,862→₹25,070\n+₹2,27,247 (+2.27%)",
    xy=(2, portfolio_values[2]),
    xytext=(1.1, portfolio_values[2] + 60000),
    fontsize=9,
    color=EXIT_COLOR,
    fontweight="bold",
    arrowprops=dict(arrowstyle="->", color=EXIT_COLOR, lw=1.5),
    bbox=dict(boxstyle="round,pad=0.4", facecolor="#111827", edgecolor=EXIT_COLOR, alpha=0.9),
    zorder=6,
)

# ─── Highlight Points ───────────────────────────────────────────────────────────
# Max = Final (monotonic curve, 0% drawdown)
ax.scatter(
    max_idx, max_val,
    color="#10b981", marker="*", s=500, zorder=5,
    label=f"Final Return (+{final_pct:.2f}%)",
)

# ─── Stats Box ───────────────────────────────────────────────────────────────────
stats_text = (
    f"━━━━━━━━━━━━━━━━━━━━━━\n"
    f"  Total P&L:  ₹{final_val - INITIAL_CAPITAL:+,.0f}\n"
    f"  Return:     {final_pct:+.3f}%\n"
    f"  Win Rate:   100% (2W / 0L)\n"
    f"  Max DD:     0.000%\n"
    f"  Qty/Trade:  1105 units (17 lots)\n"
    f"━━━━━━━━━━━━━━━━━━━━━━"
)
ax.text(
    0.02, 0.55, stats_text,
    transform=ax.transAxes,
    fontsize=10,
    fontfamily="monospace",
    verticalalignment="top",
    color="#d1d5db",
    bbox=dict(boxstyle="round,pad=0.6", facecolor="#111827", edgecolor="#374151", alpha=0.95),
    zorder=7,
)

# ─── Grid & Labels ───────────────────────────────────────────────────────────────
ax.grid(True, color=GRID_COLOR, linestyle="--", linewidth=0.8, zorder=0)
ax.set_title(
    "Quantioa Hivemind — Extreme Bull Aug 2025 (Trade-by-Trade Equity)",
    fontsize=18, fontweight="bold", pad=20,
)
ax.set_xlabel("Trade Number (Chronological)", fontsize=14, labelpad=10)
ax.set_ylabel("Portfolio Value (₹)", fontsize=14, labelpad=10)
ax.set_xticks([0, 1, 2])
ax.set_xticklabels(["Start", "After Trade 1", "After Trade 2"], fontsize=11)

# Format Y-axis
formatter = ticker.FuncFormatter(lambda val, pos: f"₹{int(val):,}")
ax.yaxis.set_major_formatter(formatter)

# Legend
leg = ax.legend(loc="upper left", frameon=True, fontsize=11)
leg.get_frame().set_facecolor("#111827")
leg.get_frame().set_edgecolor("#374151")

plt.tight_layout()

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
out_path = os.path.join(SCRIPT_DIR, "chart.png")
plt.savefig(out_path, bbox_inches="tight", facecolor=fig.get_facecolor(), transparent=False)
plt.close()
print(f"Chart saved to {out_path}")
