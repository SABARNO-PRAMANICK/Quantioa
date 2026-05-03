import re
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import csv

raw_data = """STOPPED
SHORT
₹15,754
₹6,167
ENTRY
SHORT
₹15,724
+₹0
STOPPED
SHORT
₹15,805
+₹1,837
ENTRY
SHORT
₹15,816
+₹0
STOPPED
SHORT
₹15,757
+₹1,04,714
ENTRY
SHORT
₹16,296
+₹0
STOPPED
SHORT
₹16,409
₹7,710
ENTRY
SHORT
₹16,371
+₹0
STOPPED
SHORT
₹16,330
+₹18,332
ENTRY
SHORT
₹16,426
+₹0
STOPPED
SHORT
₹16,423
+₹26,998
ENTRY
SHORT
₹16,563
+₹0
STOPPED
SHORT
₹16,559
₹8,980
ENTRY
SHORT
₹16,515
+₹0
STOPPED
LONG
₹16,693
₹9,101
ENTRY
LONG
₹16,738
+₹0
STOPPED
SHORT
₹16,585
₹11,906
ENTRY
SHORT
₹16,525
+₹0
STOPPED
SHORT
₹16,517
+₹11,075
ENTRY
SHORT
₹16,576
+₹0"""

# Clean the raw data which is broken by newlines
cleaned_lines = []
parts = raw_data.strip().split('\n')
i = 0
while i < len(parts):
    if parts[i].strip() in ['STOPPED', 'ENTRY']:
        tag = parts[i].strip()
        side = parts[i+1].strip()
        price = parts[i+2].strip()
        pnl_val = parts[i+3].strip()
        cleaned_lines.append(f"{tag} {side} {price} {pnl_val}")
        i += 4
    else:
        i += 1

# Data is newest first, reverse for chronological
cleaned_lines.reverse()

trades = []
current_entry = None

for line in cleaned_lines:
    if line.startswith('ENTRY'):
        side = 'LONG' if 'LONG' in line else 'SHORT'
        price_match = re.search(r'₹([\d,]+)', line)
        if price_match:
            price = int(price_match.group(1).replace(',', ''))
            current_entry = {'side': side, 'entry_price': price}
    elif line.startswith('STOPPED'):
        is_profit = '+' in line
        nums = re.findall(r'[\d,]+', line)
        if len(nums) >= 2:
            exit_price = int(nums[-2].replace(',', ''))
            pnl_val = int(nums[-1].replace(',', ''))
            pnl = pnl_val if is_profit else -pnl_val
            
            trades.append({
                'side': current_entry['side'] if current_entry else ('LONG' if 'LONG' in line else 'SHORT'),
                'entry_price': current_entry['entry_price'] if current_entry else 0,
                'exit_price': exit_price,
                'pnl': pnl
            })
            current_entry = None

INITIAL_CAPITAL = 10000000
portfolio_values = [INITIAL_CAPITAL]
current_val = INITIAL_CAPITAL
pnls = []

for t in trades:
    current_val += t['pnl']
    portfolio_values.append(current_val)
    pnls.append(t['pnl'])

# Calculate Metrics
total_pnl = sum(pnls)
trade_sharpe = np.mean(pnls) / np.std(pnls) if np.std(pnls) > 0 else 0
ann_sharpe = trade_sharpe * np.sqrt(252) # Assuming 1 trade per day extrapolation

print(f"TOTAL_PNL: {total_pnl}")
print(f"TRADE_SHARPE: {trade_sharpe:.4f}")
print(f"ANN_SHARPE: {ann_sharpe:.4f}")

# Plotting
x = np.arange(len(portfolio_values))
y = np.array(portfolio_values)
max_idx = np.argmax(y)
max_val = y[max_idx]
final_val = y[-1]
max_pct = ((max_val - INITIAL_CAPITAL) / INITIAL_CAPITAL) * 100
final_pct = ((final_val - INITIAL_CAPITAL) / INITIAL_CAPITAL) * 100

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
ax.plot(x, y, color=LINE_COLOR, linewidth=2.5, zorder=3, label='Live Equity Curve')
ax.scatter(x, y, color='white', edgecolors=LINE_COLOR, s=30, zorder=4, linewidths=1.5)
ax.fill_between(x, INITIAL_CAPITAL - 20000, y, color=FILL_COLOR, alpha=0.15, zorder=2)
ax.axhline(INITIAL_CAPITAL, color=REF_COLOR, linestyle='--', linewidth=1.5, alpha=0.8, zorder=1, label='Initial Capital')

ax.scatter(max_idx, max_val, color="#10b981", marker='*', s=400, zorder=5, label=f'Peak (+{max_pct:.2f}%)')
ax.scatter(len(y)-1, final_val, color="#f59e0b", marker='D', s=150, zorder=5, label=f'Final ({final_pct:+.2f}%)')

ax.grid(True, color=GRID_COLOR, linestyle='--', linewidth=0.8, zorder=0)
ax.set_title("Quantioa Hivemind — June 2022 Bear Market (Extracted)", fontsize=20, fontweight='bold', pad=20)
ax.set_xlabel("Trade Number (Chronological)", fontsize=14)
ax.set_ylabel("Portfolio Value (₹)", fontsize=14)
ax.yaxis.set_major_formatter(ticker.FuncFormatter(lambda val, pos: f'₹{int(val):,}'))

leg = ax.legend(loc='lower left', frameon=True, fontsize=12)
leg.get_frame().set_facecolor("#111827")
leg.get_frame().set_edgecolor("#374151")

plt.tight_layout()
plt.savefig('/media/sabarno/HDD-EXT48/old/Quantioa/TestResults/June2k22Bear/chart.png', bbox_inches='tight')

# CSV Output
with open('/media/sabarno/HDD-EXT48/old/Quantioa/TestResults/June2k22Bear/trades.csv', 'w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=['trade_num', 'side', 'entry_price', 'exit_price', 'pnl'])
    writer.writeheader()
    for i, t in enumerate(trades):
        t['trade_num'] = i + 1
        writer.writerow(t)
