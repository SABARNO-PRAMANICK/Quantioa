import os
import io
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from datetime import datetime
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image

from quantioa.backtest.report import BacktestReport
from quantioa.analytics.vc_metrics import VCMetricsReport

class TearsheetGenerator:
    """
    Automates the generation of Institutional Grade PDF Tearsheets for sharing with 
    Allocators and Venture Capitalists.
    """
    
    def __init__(self, output_dir: str = "reports/"):
        self.output_dir = output_dir
        os.makedirs(output_dir, exist_ok=True)
        self.styles = getSampleStyleSheet()
        
        self.styles.add(ParagraphStyle(
            name='ReportTitle',
            parent=self.styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor("#1e3a8a"),
            spaceAfter=20,
            alignment=1 # Center
        ))
        
        self.styles.add(ParagraphStyle(
            name='SectionHeader',
            parent=self.styles['Heading2'],
            fontSize=14,
            textColor=colors.HexColor("#334155"),
            spaceBefore=15,
            spaceAfter=10
        ))

    def generate(self, bt_report: BacktestReport, vc_report: VCMetricsReport | None = None) -> str:
        """Generates a PDF tearsheet combining Strategy performance and VCTraction (if available)"""
        
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = os.path.join(self.output_dir, f"Tearsheet_{bt_report.strategy_id}_{timestamp_str}.pdf")
        
        doc = SimpleDocTemplate(filename, pagesize=letter, rightMargin=72, leftMargin=72, topMargin=72, bottomMargin=72)
        elements = []
        
        # 1. Header
        elements.append(Paragraph(f"Institutional Data Room Tearsheet", self.styles['ReportTitle']))
        elements.append(Paragraph(f"Strategy: {bt_report.strategy_id} | Symbol: {bt_report.symbol}", self.styles['Normal']))
        elements.append(Paragraph(f"Generated on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}", self.styles['Normal']))
        elements.append(Spacer(1, 20))
        
        # 2. Risk Adjusted Performance Matrix
        elements.append(Paragraph("I. Risk-Adjusted Performance Matrix", self.styles['SectionHeader']))
        
        perf_data = [
            ["Metric", "Value", "Benchmark Threshold"],
            ["Compound Annual Growth Rate (CAGR)", f"{bt_report.metrics.cagr:.2f}%", "> 15%"],
            ["Max Drawdown (MDD)", f"{bt_report.metrics.max_drawdown_pct:.2f}%", "< 10%"],
            ["Sharpe Ratio (Risk Free = 6.5%)", f"{bt_report.metrics.sharpe_ratio:.2f}", "> 1.5"],
            ["Sortino Ratio", f"{bt_report.metrics.sortino_ratio:.2f}", "> 2.0"],
            ["Profit Factor", f"{bt_report.metrics.profit_factor:.2f}", "> 1.4"],
            ["Alpha (Jensen's)", f"{bt_report.metrics.alpha_jensen/100:.4f}", "> 0.0"],
        ]
        
        t1 = Table(perf_data, colWidths=[200, 100, 150])
        t1.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor("#0f172a")),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.white),
            ('GRID', (0, 0), (-1, -1), 1, colors.HexColor("#cbd5e1"))
        ]))
        elements.append(t1)
        elements.append(Spacer(1, 20))
        
        # --- Charts ---
        buf_eq = self._render_equity_curve(bt_report.equity_curve)
        buf_dd = self._render_drawdown_chart(bt_report.equity_curve)
        buf_hm = self._render_monthly_heatmap(bt_report.equity_curve)
        
        elements.append(Image(buf_eq, width=450, height=225))
        elements.append(Spacer(1, 10))
        elements.append(Image(buf_dd, width=450, height=170))
        elements.append(Spacer(1, 10))
        elements.append(Image(buf_hm, width=450, height=170))
        elements.append(Spacer(1, 20))
        
        # 3. Market Cycle Attribution
        elements.append(Paragraph("II. Market Cycle & Regime Attribution", self.styles['SectionHeader']))
        
        regime_data = [["Market Phase", "Net P&L Attribution"]]
        for regime, pnl in bt_report.regime_performance.items():
            regime_data.append([regime, f"${pnl:,.2f}"])
            
        t2 = Table(regime_data, colWidths=[200, 100])
        t2.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
            ('GRID', (0, 0), (-1, -1), 1, colors.HexColor("#cbd5e1"))
        ]))
        elements.append(t2)
        elements.append(Spacer(1, 20))
        
        # 4. VC Traction Metrics (Optional B2B SaaS View)
        if vc_report:
            elements.append(Paragraph("III. B2B SaaS Commercial Traction", self.styles['SectionHeader']))
            vc_data = [
                ["Metric", "Value", "Description"],
                ["LTV:CAC Ratio", f"{vc_report.ltv_cac_ratio:.1f}x", "Lifetime Value to Acquisition. Target >3x"],
                ["Net Retention Rate (NRR)", f"{vc_report.nrr_pct:.1f}%", "Revenue retention after churn. Target >110%"],
                ["DAU / MAU (Stickiness)", f"{vc_report.stickiness_ratio:.1f}%", "Daily active engagement. Target >20%"],
                ["Monthly Recurring Revenue", f"${vc_report.mrr:,.0f}", "Platform subscription revenue"]
            ]
            
            t3 = Table(vc_data, colWidths=[150, 100, 200])
            t3.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ('GRID', (0, 0), (-1, -1), 1, colors.HexColor("#cbd5e1"))
            ]))
            elements.append(t3)

        # Assemble PDF
        doc.build(elements)
        return filename

    def _render_equity_curve(self, equity_curve: dict) -> io.BytesIO:
        plt.figure(figsize=(8, 4), facecolor='#0f172a')
        ax = plt.gca()
        ax.set_facecolor('#0f172a')
        
        if not equity_curve:
            buf = io.BytesIO()
            plt.savefig(buf, format='png', facecolor='#0f172a')
            plt.close()
            buf.seek(0)
            return buf
            
        dates = list(equity_curve.keys())
        values = list(equity_curve.values())
        
        ax.plot(dates, values, color='#3b82f6', linewidth=2)
        ax.fill_between(dates, values, min(values) * 0.99, color='#3b82f6', alpha=0.2)
        
        ax.set_title('Equity Curve (Capital + Unrealized)', color='white', pad=15)
        ax.tick_params(colors='#94a3b8')
        for spine in ax.spines.values():
            spine.set_color('#334155')
            
        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png', facecolor='#0f172a', edgecolor='none')
        plt.close()
        buf.seek(0)
        return buf

    def _render_monthly_heatmap(self, equity_curve: dict) -> io.BytesIO:
        plt.figure(figsize=(8, 3), facecolor='#0f172a')
        ax = plt.gca()
        ax.set_facecolor('#0f172a')
        
        if not equity_curve:
            buf = io.BytesIO()
            plt.savefig(buf, format='png', facecolor='#0f172a')
            plt.close()
            buf.seek(0)
            return buf
            
        s_equity = pd.Series(equity_curve)
        if len(s_equity) > 0:
            s_monthly = s_equity.resample('ME').last().pct_change() * 100
            
            if len(s_monthly.dropna()) > 0:
                df = s_monthly.dropna().reset_index()
                df['year'] = df['index'].dt.year
                df['month'] = df['index'].dt.month
                pivot = df.pivot(index='year', columns='month', values=0)
                
                im = ax.imshow(pivot, cmap='RdYlGn', aspect='auto', vmin=-10, vmax=10)
                plt.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
                
                ax.set_yticks(np.arange(len(pivot.index)))
                ax.set_yticklabels(pivot.index, color='#94a3b8')
                ax.set_xticks(np.arange(len(pivot.columns)))
                ax.set_xticklabels([datetime(2000, m, 1).strftime('%b') for m in pivot.columns], color='#94a3b8')
                
                for i in range(len(pivot.index)):
                    for j in range(len(pivot.columns)):
                        val = pivot.iloc[i, j]
                        if not np.isnan(val):
                            ax.text(j, i, f"{val:.1f}%", ha="center", va="center", color="black" if abs(val) < 6 else "white", fontsize=8)
                            
        ax.set_title('Monthly Returns Heatmap (%)', color='white', pad=15)
        for spine in ax.spines.values():
            spine.set_color('#334155')
            
        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png', facecolor='#0f172a', edgecolor='none')
        plt.close()
        buf.seek(0)
        return buf

    def _render_drawdown_chart(self, equity_curve: dict) -> io.BytesIO:
        plt.figure(figsize=(8, 3), facecolor='#0f172a')
        ax = plt.gca()
        ax.set_facecolor('#0f172a')
        
        if not equity_curve:
            buf = io.BytesIO()
            plt.savefig(buf, format='png', facecolor='#0f172a')
            plt.close()
            buf.seek(0)
            return buf
            
        s_equity = pd.Series(equity_curve)
        s_roll_max = s_equity.cummax()
        s_drawdown = (s_equity - s_roll_max) / s_roll_max * 100
        
        dates = s_drawdown.index
        values = s_drawdown.values
        
        ax.fill_between(dates, values, 0, color='#ef4444', alpha=0.5)
        ax.plot(dates, values, color='#ef4444', linewidth=1)
        
        ax.set_title('Underwater Drawdown (%)', color='white', pad=15)
        ax.tick_params(colors='#94a3b8')
        for spine in ax.spines.values():
            spine.set_color('#334155')
            
        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png', facecolor='#0f172a', edgecolor='none')
        plt.close()
        buf.seek(0)
        return buf
