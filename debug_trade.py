import asyncio
from pathlib import Path
from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.engine.historical_source import HistoricalDataSource
from quantioa.engine.trading_loop import TradingLoop
from quantioa.models.enums import TradeSignal
from quantioa.engine.signal_generator import SignalOutput

async def run():
    source = HistoricalDataSource(
        file_path="/media/sabarno/HDD-EXT43/old/Quantioa/data/nifty50/NIFTY50_2024.csv",
        symbol="NIFTY50",
        resample_minutes=1
    )
    broker = PaperTradingAdapter(initial_capital=10000000.0)
    loop = TradingLoop(broker, capital=10000000.0, symbol="NIFTY50", trade_quantity=65)

    print("Starting tick simulation...")
    async for event in source.get_events():
        result = await loop.process_tick(event)
        
        # force a BUY signal halfway
        if loop.stats.ticks_processed == 100:
            ai_signal = SignalOutput(
                signal=TradeSignal.BUY,
                confidence=0.95,
                strength=0.95
            )
            print(f"Tick 100: Submitting {ai_signal.signal} signal")
            
            confirmation = loop.confirmation.check(
                signal=ai_signal,
                risk_allowed=loop.risk.is_trading_allowed(),
                current_position_count=0
            )
            
            print(f"Confirmation Approved: {confirmation.approved}")
            if not confirmation.approved:
                print(f"Reasons: {confirmation.reasons}")
            
            try:
                await loop._open_position(event, ai_signal, 10.0, custom_qty=65)
                print(f"Open position success! _in_position: {loop._in_position}")
            except Exception as e:
                print(f"Open position error: {e}")
            break

if __name__ == "__main__":
    asyncio.run(run())
