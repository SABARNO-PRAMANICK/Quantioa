# pyrefly: ignore [missing-import]
import pytest
import asyncio
import time
import subprocess
from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.models.enums import OrderStatus, TradeSide, VolatilityRegime
from quantioa.models.types import Order, Tick, IndicatorSnapshot
from quantioa.risk.perp_margin_risk import PerpMarginRisk
from quantioa.engine.anomaly_detector import AnomalyDetector
from quantioa.increments.inc2_volatility import RegimeResult

@pytest.fixture
def broker():
    return PaperTradingAdapter(initial_capital=50_000)

@pytest.mark.asyncio
async def test_paper_trading(broker):
    await broker.connect()
    broker.set_price("BTC-USD-PERP", 65000.0)
    
    order = Order(symbol="BTC-USD-PERP", side=TradeSide.LONG, quantity=1, price=65000.0)
    resp = await broker.place_order(order)
    assert resp.status == OrderStatus.FILLED
    
    positions = await broker.get_positions()
    assert len(positions) == 1
    assert positions[0].symbol == "BTC-USD-PERP"
    
    broker.set_price("BTC-USD-PERP", 66000.0)
    close_order = Order(symbol="BTC-USD-PERP", side=TradeSide.SHORT, quantity=1)
    await broker.place_order(close_order)
    
    balance = await broker.get_balance()
    assert balance["realized_pnl"] == 1000.0
    await broker.disconnect()

def test_risk_layers():
    risk = PerpMarginRisk(capital=50_000, liquidation_cushion_pct=2.0, max_trailing_drawdown_pct=0.6)
    
    safe_params = dict(
        symbol="BTC/USDC:USDC",
        side="LONG",
        size_usd=10000,
        leverage=10,
        mark_price=65000,
        last_traded_price=65000,
        liquidation_price=50000,
        funding_rate=0.0001,
        available_margin=50000,
        required_margin=1000,
        current_positions=[],
        oi_change_pct=0.0,
        price_velocity=0.0,
        adl_quartile=1
    )
    
    l1_params = safe_params.copy()
    l1_params["liquidation_price"] = 64500
    assert not risk.evaluate_entry(**l1_params)[0].passed

    l2_params = safe_params.copy()
    l2_params["last_traded_price"] = 64000
    assert not risk.evaluate_entry(**l2_params)[1].passed
    
    l3_params = safe_params.copy()
    l3_params["available_margin"] = 1000
    l3_params["required_margin"] = 1000
    assert not risk.evaluate_entry(**l3_params)[2].passed
    
    l4_params = safe_params.copy()
    l4_params["funding_rate"] = 0.05
    assert not risk.evaluate_entry(**l4_params)[3].passed

    risk.update_equity(40_000)
    assert not risk.evaluate_entry(**safe_params)[4].passed
    
    l6_params = safe_params.copy()
    l6_params["oi_change_pct"] = 10.0
    l6_params["price_velocity"] = 100.0
    assert not risk.evaluate_entry(**l6_params)[5].passed
    
    l7_params = safe_params.copy()
    l7_params["symbol"] = "ETH/USDC:USDC"
    l7_params["current_positions"] = [{"symbol": "BTC/USDC:USDC"}]
    assert not risk.evaluate_entry(**l7_params)[6].passed
    
    l8_params = safe_params.copy()
    l8_params["adl_quartile"] = 4
    assert not risk.evaluate_entry(**l8_params)[7].passed

@pytest.mark.asyncio
async def test_hot_path_load():
    queue = asyncio.PriorityQueue()
    detector = AnomalyDetector(queue)
    ticks_to_process = 5000
    start_time = time.time()
    
    snapshot = IndicatorSnapshot(rsi=50, macd_hist=0, ema_9=100, ema_21=100, obv=0)
    regime = RegimeResult(regime=VolatilityRegime.NORMAL, volatility_pct=1.0, 
                          position_size_multiplier=1.0, stop_loss_multiplier=1.0,
                          recommended_strategy="Balanced",
                          is_transitioning=False, regime_stability=1.0)
    
    for i in range(ticks_to_process):
        tick = Tick(symbol="BTC-USD-PERP", open=65000, high=65000 + i*0.1, low=65000, close=65000 + i*0.1, volume=10 + i%5, timestamp=time.time())
        await detector.on_tick(tick, snapshot, 0.0, None, regime)
        
    elapsed = time.time() - start_time
    tps = ticks_to_process / elapsed
    assert tps > 500

@pytest.mark.asyncio
async def test_zscore_wake():
    queue = asyncio.PriorityQueue()
    detector = AnomalyDetector(queue)
    snapshot = IndicatorSnapshot(rsi=10, macd_hist=-10, ema_9=90, ema_21=100, obv=-500)
    regime = RegimeResult(regime=VolatilityRegime.HIGH_VOL, volatility_pct=5.0, 
                          position_size_multiplier=0.7, stop_loss_multiplier=1.25,
                          recommended_strategy="Mean Reversion / Defensive",
                          is_transitioning=True, regime_stability=0.1)
    
    for i in range(50):
        tick = Tick(symbol="ETH-USD-PERP", open=3000, high=3000, low=3000 - i*10, close=3000 - i*10, volume=1000 * i, timestamp=time.time())
        res = await detector.on_tick(tick, snapshot, 50.0, 1.0, regime)
        if res.triggered:
            break
            
    assert queue.qsize() > 0

def test_docker_compose():
    import shutil
    import yaml

    with open("docker-compose.yml") as f:
        data = yaml.safe_load(f)
    assert "services" in data
    assert "trading-engine" in data["services"]

    if not shutil.which("docker"):
        pytest.skip("Docker CLI is not installed on this host; YAML structure validated.")
    res = subprocess.run(["docker", "compose", "config"], capture_output=True, text=True, check=False)
    assert res.returncode == 0
    assert "services" in res.stdout

