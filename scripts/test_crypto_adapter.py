import asyncio
import logging
import os
from quantioa.broker.crypto_adapter import CryptoAdapter
from quantioa.models.enums import TradeSide

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_crypto_adapter")

async def test_hyperliquid():
    # Force testnet for safety
    os.environ["HYPERLIQUID_MAINNET"] = "false"
    
    logger.info("Initializing CryptoAdapter for Hyperliquid Testnet...")
    
    # Use a dummy wallet address for the test
    test_user_id = "0x0000000000000000000000000000000000000000"
    
    try:
        adapter = CryptoAdapter(user_id=test_user_id)
        
        logger.info("Connecting to Hyperliquid...")
        await adapter.connect()
        
        symbol = "BTC/USDC:USDC"
        
        logger.info(f"Fetching market data for {symbol}...")
        quote = await adapter.get_quote(symbol)
        logger.info(f"Quote received: {quote}")
        
        mark_price = await adapter.get_mark_price(symbol)
        logger.info(f"Mark price: {mark_price}")
        
        funding = await adapter.get_funding_rate(symbol)
        logger.info(f"Funding rate: {funding}")
        
        logger.info("Closing adapter...")
        await adapter.disconnect()
        logger.info("Test complete!")
        
    except Exception as e:
        logger.error(f"Test failed: {e}")

if __name__ == "__main__":
    asyncio.run(test_hyperliquid())
