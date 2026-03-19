from dataclasses import dataclass
from datetime import datetime
from typing import List

@dataclass
class UserActivity:
    user_id: str
    active_days: int
    revenue_generated: float
    acquisition_cost: float
    churn_probability: float

@dataclass
class VCMetricsReport:
    timestamp: datetime
    # Engagement
    dau: int   # Daily Active Users
    mau: int   # Monthly Active Users
    stickiness_ratio: float # DAU / MAU
    
    # Financials
    arpu: float # Average Revenue Per User
    ltv: float  # Lifetime Value
    cac: float  # Customer Acquisition Cost
    ltv_cac_ratio: float
    
    # Retention
    mrr: float  # Monthly Recurring Revenue
    nrr_pct: float  # Net Retention Rate (Expansion - Churn)
    gross_churn_pct: float

class VCTractionAnalytics:
    """
    Computes institutional traction and business viability metrics.
    Crucial for reporting backtest platform performance to VCs.
    """
    
    def calculate_metrics(self, active_users: List[UserActivity], mrr: float, total_marketing_spend: float) -> VCMetricsReport:
        num_users = len(active_users)
        
        if num_users == 0:
            return VCMetricsReport(datetime.now(), 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            
        # Simplified DAU/MAU heuristic for demonstration
        dau = int(num_users * 0.3)
        mau = num_users
        stickiness = (dau / mau) * 100 if mau > 0 else 0
        
        # Financials
        total_revenue = sum(u.revenue_generated for u in active_users)
        arpu = total_revenue / num_users if num_users > 0 else 0
        
        avg_churn_prob = sum(u.churn_probability for u in active_users) / num_users if num_users > 0 else 0.05
        avg_lifespan_months = 1.0 / avg_churn_prob if avg_churn_prob > 0 else 24.0
        
        ltv = arpu * avg_lifespan_months
        cac = total_marketing_spend / num_users if num_users > 0 else 0
        ltv_cac = ltv / cac if cac > 0 else float('inf')
        
        # Retention (Simplified)
        gross_churn_pct = avg_churn_prob * 100
        nrr_pct = 100.0 - gross_churn_pct + 5.0 # Example 5% expansion revenue
        
        return VCMetricsReport(
            timestamp=datetime.now(),
            dau=dau,
            mau=mau,
            stickiness_ratio=stickiness,
            arpu=arpu,
            ltv=ltv,
            cac=cac,
            ltv_cac_ratio=ltv_cac,
            mrr=mrr,
            nrr_pct=nrr_pct,
            gross_churn_pct=gross_churn_pct
        )
