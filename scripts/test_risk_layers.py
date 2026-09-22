import asyncio
import logging
from quantioa.risk.perp_margin_risk import PerpMarginRisk

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_risk_layers")

def test_risk():
    logger.info("Initializing PerpMarginRisk...")
    risk_engine = PerpMarginRisk(capital=50000.0)
    
    logger.info("Testing valid LONG order (All pass)...")
    results = risk_engine.evaluate_entry(
        symbol="BTC/USDC:USDC",
        side="LONG",
        size_usd=5000.0,
        leverage=5,
        mark_price=67000.0,
        last_traded_price=67000.0,
        liquidation_price=54000.0,
        funding_rate=0.0001,
        available_margin=50000.0,
        required_margin=1000.0,
        current_positions=[],
        oi_change_pct=0.0,
        price_velocity=0.0,
        adl_quartile=0
    )
    passed = risk_engine.all_passed(results)
    logger.info(f"Valid Order Check: passed={passed}")
    if not passed:
        for r in results:
            if not r.passed:
                logger.error(f"Failed {r.layer}: {r.reason}")

    # Test L1: Liquidation Gate
    logger.info("Testing Liquidation Gate (L1) rejection...")
    results_l1 = risk_engine.evaluate_entry(
        symbol="BTC/USDC:USDC",
        side="LONG",
        size_usd=5000.0,
        leverage=5,
        mark_price=67000.0,
        liquidation_price=66500.0, # Too close!
    )
    passed_l1 = risk_engine.all_passed(results_l1)
    logger.info(f"Liquidation Gate Check: passed={passed_l1}")
    
    # Test L6: Cascade Detection
    logger.info("Testing Cascade Detection (L6) rejection...")
    results_l6 = risk_engine.evaluate_entry(
        symbol="BTC/USDC:USDC",
        side="LONG",
        size_usd=5000.0,
        leverage=5,
        mark_price=67000.0,
        liquidation_price=54000.0,
        oi_change_pct=-10.0, # Dropping OI
        price_velocity=-100.0 # Crashing price
    )
    passed_l6 = risk_engine.all_passed(results_l6)
    logger.info(f"Cascade Detection Check: passed={passed_l6}")
    
    # Test L5: Drawdown Veto
    logger.info("Testing Drawdown Veto (L5) rejection...")
    risk_engine.update_equity(48000.0) # Down 4%
    results_l5 = risk_engine.evaluate_entry(
        symbol="BTC/USDC:USDC",
        side="LONG",
        size_usd=5000.0,
        leverage=5,
        mark_price=67000.0,
        liquidation_price=54000.0
    )
    passed_l5 = risk_engine.all_passed(results_l5)
    logger.info(f"Drawdown Veto Check: passed={passed_l5}")

if __name__ == "__main__":
    test_risk()
