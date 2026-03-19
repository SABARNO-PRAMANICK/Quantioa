import os
from datetime import datetime
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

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

        # Assmeble PDF
        doc.build(elements)
        return filename
