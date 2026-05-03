import os
import re
import matplotlib.pyplot as plt
import pandas as pd

def parse_and_plot():
    data = """
STOPPEDFLAT₹24,003₹3,461
ENTRYSHORT₹23,952+₹0
STOPPEDFLAT₹23,798₹613
ENTRYSHORT₹23,791+₹0
STOPPEDFLAT₹23,861+₹2,835
ENTRYSHORT₹23,907+₹0
STOPPEDFLAT₹23,966+₹1,541
ENTRYSHORT₹23,992+₹0
STOPPEDFLAT₹23,057₹3,471
ENTRYSHORT₹23,015+₹0
ENTRYSHORT₹23,015+₹0
STOPPEDFLAT₹22,944₹4,516
ENTRYSHORT₹22,888+₹0
STOPPEDFLAT₹22,966₹4,726
ENTRYSHORT₹22,908+₹0
STOPPEDFLAT₹22,663₹3,710
ENTRYSHORT₹22,617+₹0
STOPPEDFLAT₹22,695₹7,298
ENTRYSHORT₹22,604+₹0
STOPPEDFLAT₹22,693₹2,669
ENTRYSHORT₹22,654+₹0
STOPPEDFLAT₹22,810₹1,192
ENTRYSHORT₹22,797+₹0
STOPPEDFLAT₹22,349+₹5,426
ENTRYSHORT₹22,421+₹0
STOPPEDFLAT₹22,533+₹5,940
ENTRYSHORT₹22,626+₹0
STOPPEDFLAT₹22,986₹4,286
ENTRYSHORT₹22,933+₹0
STOPPEDFLAT₹23,099+₹15,345
ENTRYSHORT₹23,337+₹0
STOPPEDFLAT₹23,412₹3,205
ENTRYSHORT₹23,374+₹0
STOPPEDFLAT₹22,949+₹4,672
ENTRYSHORT₹23,011+₹0
STOPPEDFLAT₹22,721+₹3,411
ENTRYSHORT₹22,767+₹0
STOPPEDFLAT₹22,534₹1,915
ENTRYSHORT₹22,512+₹0
STOPPEDFLAT₹23,197+₹7,884
ENTRYSHORT₹23,301+₹0
STOPPEDFLAT₹23,011+₹16,960
ENTRYSHORT₹23,231+₹0
STOPPEDFLAT₹23,859₹2,803
ENTRYSHORT₹23,826+₹0
STOPPEDFLAT₹23,825₹2,222
ENTRYSHORT₹23,798+₹0
STOPPEDFLAT₹23,563₹4,438
ENTRYSHORT₹23,508+₹0
STOPPEDFLAT₹23,497₹8,802
ENTRYSHORT₹23,386+₹0
STOPPEDFLAT₹23,168₹766
ENTRYSHORT₹23,160+₹0
STOPPEDFLAT₹23,192₹3,866
ENTRYSHORT₹23,145+₹0
STOPPEDFLAT₹23,247+₹6,975
ENTRYSHORT₹23,339+₹0
STOPPEDFLAT₹23,715₹676
ENTRYSHORT₹23,709+₹0
STOPPEDFLAT₹23,625+₹21,713
ENTRYSHORT₹23,906+₹0
STOPPEDFLAT₹24,019+₹16,500
ENTRYSHORT₹24,233+₹0
STOPPEDFLAT₹24,187+₹3,282
ENTRYSHORT₹24,232+₹0
STOPPEDFLAT₹24,181₹13,643
ENTRYSHORT₹24,008+₹0
STOPPEDFLAT₹23,885₹2,448
ENTRYSHORT₹23,856+₹0
STOPPEDFLAT₹24,595₹1,526
ENTRYSHORT₹24,578+₹0
STOPPEDFLAT₹24,636+₹8,785
ENTRYSHORT₹24,751+₹0
STOPPEDFLAT₹24,607₹1,931
ENTRYSHORT₹24,584+₹0
STOPPEDFLAT₹24,645₹10,445
ENTRYSHORT₹24,513+₹0
STOPPEDFLAT₹24,393₹3,119
ENTRYSHORT₹24,356+₹0
STOPPEDFLAT₹24,707+₹12,602
"""

    capital = 10_000_000
    trades = []
    
    # Parse lines exactly as provided
    for line in data.strip().split('\n'):
        if 'STOPPEDFLAT' in line:
            # Extract the PnL part from the end (e.g. STOPPEDFLAT₹24,003₹3,461  -> 3461)
            pnl_str = line.split('₹')[-1].replace(',', '')
            if '+₹' in line:
                pnl = float(pnl_str)
            else:
                pnl = -float(pnl_str)
            trades.append(pnl)
            
    # The user noted the list was parsed upside down (chronologically backward)
    # The last trade was -3461, and the first was +12602. Reversing fixes this.
    trades.reverse()

    # Reconstruct the chronological equity curve
    equity = [capital]
    for pnl in trades:
        equity.append(equity[-1] + pnl)
    
    # Visualization
    plt.figure(figsize=(14, 7), facecolor='#0d1117')
    ax = plt.gca()
    ax.set_facecolor('#0d1117')
    
    # Base curve with visible markers for 'these points are visible'
    ax.plot(equity, linewidth=2, color='#3b82f6', marker='o', markersize=4, markerfacecolor='#ffffff', markeredgewidth=0, label='Live Equity Curve')
    
    # Fill under curve
    ax.fill_between(range(len(equity)), equity, capital, alpha=0.15, color='#3b82f6')
    
    # Baseline Break Even
    ax.axhline(y=capital, color='#ef4444', linestyle='--', alpha=0.6, label='Initial Capital (Break Even)')
    
    # Peak marker
    peak_idx = equity.index(max(equity))
    peak_val = max(equity)
    ax.plot(peak_idx, peak_val, marker='*', markersize=16, color='#10b981', label=f'Maximum Run-up (+{((peak_val-capital)/capital)*100:.2f}%)')
    
    # Final marker
    ax.plot(len(equity)-1, equity[-1], marker='D', markersize=10, color='#f59e0b', label=f'Final Return (+{((equity[-1]-capital)/capital)*100:.2f}%)')
    
    # Styling for aesthetics
    ax.set_title('Quantioa Hivemind — US-Iran War Crisis (Trade-by-Trade Equity)', fontsize=16, fontweight='bold', color='white', pad=20)
    ax.set_ylabel('Portfolio Value (₹)', fontsize=13, color='#c9d1d9')
    ax.set_xlabel('Trade Number (Chronological)', fontsize=13, color='#c9d1d9')
    
    # Spine styling
    for spine in ax.spines.values():
        spine.set_color('#30363d')
    ax.tick_params(colors='#c9d1d9', which='both')
    
    ax.grid(True, linestyle=':', alpha=0.2, color='white')
    legend = ax.legend(loc='lower left', frameon=True, facecolor='#161b22', edgecolor='#30363d', labelcolor='white')
    
    # Y-axis formatter
    current_values = ax.get_yticks()
    ax.set_yticks(current_values) # Fix userwarning 
    ax.set_yticklabels(['₹{:,.0f}'.format(x) for x in current_values])
    
    # Save the plot
    out_dir = "/media/sabarno/HDD-EXT44/old/Quantioa/TestResults/IranWarCrisis"
    os.makedirs(out_dir, exist_ok=True)
    plt.savefig(os.path.join(out_dir, 'equity_chart.png'), dpi=300, bbox_inches='tight', facecolor='#0d1117')
    
    # Also save the equity data
    pd.DataFrame({"Trade_Count": range(len(equity)), "Equity": equity}).to_csv(os.path.join(out_dir, 'equity_progression.csv'), index=False)
    print(f"Chart saved perfectly! Peak was {peak_val}, final was {equity[-1]}")

if __name__ == '__main__':
    parse_and_plot()
