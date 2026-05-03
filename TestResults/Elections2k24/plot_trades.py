import re
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import csv

raw_data = """STOPPEDLONG₹24,420₹6,954
ENTRYLONG₹24,471+₹0
STOPPEDLONG₹24,427+₹38,983
ENTRYLONG₹24,125+₹0
ENTRYLONG₹24,125+₹0
STOPPEDLONG₹24,034₹6,514
ENTRYLONG₹24,082+₹0
ENTRYLONG₹24,082+₹0
STOPPEDSHORT₹24,029₹5,125
ENTRYSHORT₹23,953+₹0
STOPPEDLONG₹24,202+₹4,320
ENTRYLONG₹24,167+₹0
STOPPEDLONG₹24,209₹5,287
ENTRYLONG₹24,248+₹0
STOPPEDLONG₹24,186₹15,759
ENTRYLONG₹24,305+₹0
STOPPEDSHORT₹23,410+₹44,186
ENTRYSHORT₹23,752+₹0
STOPPEDSHORT₹23,591₹14,716
ENTRYSHORT₹23,480+₹0
STOPPEDSHORT₹23,473+₹5,382
ENTRYSHORT₹23,517+₹0
STOPPEDSHORT₹23,615+₹68,102
ENTRYSHORT₹24,141+₹0
STOPPEDSHORT₹24,191+₹5,919
ENTRYSHORT₹24,239+₹0
STOPPEDSHORT₹24,145₹281
ENTRYSHORT₹24,145+₹0
STOPPEDSHORT₹24,187+₹3,546
ENTRYSHORT₹24,217+₹0
STOPPEDLONG₹24,436+₹14,133
ENTRYLONG₹24,325+₹0
STOPPEDSHORT₹23,995₹2,106
ENTRYSHORT₹23,981+₹0
STOPPEDSHORT₹23,955₹9,079
ENTRYSHORT₹23,888+₹0"""

lines = raw_data.strip().split('\n')
lines.reverse()

trades = []
current_entry = None

for line in lines:
    if line.startswith('ENTRY'):
        side = 'LONG' if 'LONG' in line else 'SHORT'
        price_match = re.search(r'₹([\d,]+)', line)
        if price_match:
            price = int(price_match.group(1).replace(',', ''))
            current_entry = {'side': side, 'entry_price': price}
    elif line.startswith('STOPPED'):
        if current_entry is None:
            side = 'LONG' if 'LONG' in line else 'SHORT'
            current_entry = {'side': side, 'entry_price': 0}
        
        is_profit = '+' in line
        nums = re.findall(r'[\d,]+', line)
        if len(nums) >= 2:
            exit_price = int(nums[-2].replace(',', ''))
            pnl_val = int(nums[-1].replace(',', ''))
            pnl = pnl_val if is_profit else -pnl_val
            
            trades.append({
                'side': current_entry['side'],
                'entry_price': current_entry['entry_price'],
                'exit_price': exit_price,
                'pnl': pnl
            })
            current_entry = None

INITIAL_CAPITAL = 10000000
portfolio_values = [INITIAL_CAPITAL]
current_val = INITIAL_CAPITAL

for t in trades:
    current_val += t['pnl']
    portfolio_values.append(current_val)

x = np.arange(len(portfolio_values))
y = np.array(portfolio_values)

# Identify max run-up and final return
max_idx = np.argmax(y)
max_val = y[max_idx]
final_val = y[-1]

max_pct = ((max_val - INITIAL_CAPITAL) / INITIAL_CAPITAL) * 100
final_pct = ((final_val - INITIAL_CAPITAL) / INITIAL_CAPITAL) * 100

# Plot Aesthetic Setup
BG_COLOR = "#0b0f19"
GRID_COLOR = "#1f2937"
TEXT_COLOR = "#f3f4f6"
LINE_COLOR = "#3b82f6"
FILL_COLOR = "#3b82f6"
REF_COLOR = "#ef4444"

plt.rcParams.update({
    "figure.facecolor": BG_COLOR,
    "axes.facecolor": BG_COLOR,
    "axes.edgecolor": "#374151",
    "axes.labelcolor": TEXT_COLOR,
    "xtick.color": TEXT_COLOR,
    "ytick.color": TEXT_COLOR,
    "text.color": TEXT_COLOR,
    "font.family": "sans-serif"
})

fig, ax = plt.subplots(figsize=(14, 7), dpi=300)

# Main line
ax.plot(x, y, color=LINE_COLOR, linewidth=2.5, zorder=3, label='Live Equity Curve')
# Scatter points
ax.scatter(x, y, color='white', edgecolors=LINE_COLOR, s=30, zorder=4, linewidths=1.5)
# Area fill
ax.fill_between(x, INITIAL_CAPITAL - 20000, y, color=FILL_COLOR, alpha=0.15, zorder=2)

# Initial Capital Line
ax.axhline(INITIAL_CAPITAL, color=REF_COLOR, linestyle='--', linewidth=1.5, alpha=0.8, zorder=1, label='Initial Capital (Break Even)')

# Highlight Max Run-up
ax.scatter(max_idx, max_val, color="#10b981", marker='*', s=400, zorder=5, label=f'Maximum Run-up (+{max_pct:.2f}%)')
# Highlight Final Return
ax.scatter(len(y)-1, final_val, color="#f59e0b", marker='D', s=150, zorder=5, label=f'Final Return ({final_pct:+.2f}%)')

# Grid and formatting
ax.grid(True, color=GRID_COLOR, linestyle='--', linewidth=0.8, zorder=0)
ax.set_title("Quantioa Hivemind — US Elections 2024 (Trade-by-Trade Equity)", fontsize=20, fontweight='bold', pad=20)
ax.set_xlabel("Trade Number (Chronological)", fontsize=14, labelpad=10)
ax.set_ylabel("Portfolio Value (₹)", fontsize=14, labelpad=10)

# Format Y-axis with commas and Rupee symbol
formatter = ticker.FuncFormatter(lambda val, pos: f'₹{int(val):,}')
ax.yaxis.set_major_formatter(formatter)

# Legend
leg = ax.legend(loc='lower left', frameon=True, fontsize=12)
leg.get_frame().set_facecolor("#111827")
leg.get_frame().set_edgecolor("#374151")

plt.tight_layout()
plt.savefig('/media/sabarno/HDD-EXT48/old/Quantioa/TestResults/Elections2k24/chart.png', bbox_inches='tight', facecolor=fig.get_facecolor(), transparent=False)
plt.close()
print("Chart saved.")
