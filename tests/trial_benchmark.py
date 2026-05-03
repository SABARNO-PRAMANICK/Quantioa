import asyncio
import sys
import os

# Ensure the src directory is in the path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../src')))

from quantioa.llm.client import chat_with_reasoning
from quantioa.prompts.optimization import SYSTEM, user_prompt

# Using the requested target models to benchmark accuracy of Confluence matrix interpretation
EVALUATION_MODELS = [
    "alpha-generator-qwen", 
    "alpha-generator-grok", 
    "alpha-generator-glm",
    "alpha-generator-fallback-1" # The old gemini model for baseline
]

# Provide a mock highly bullish tick data frame that 
# should undeniably generate a BUY response based on the SYSTEM ruleset.
MOCK_INDICATORS = {
    "rsi": 65.5,          # Valid capacity (20 to 80)
    "macd_hist": 2.55,    # Positive (MACD > 0)
    "atr": 15.0,
    "close": 24000.0
}

MOCK_STATE = {
    "regime": "BULL_TREND",
    "volatility": "NORMAL",
    "natr": 0.05,
    "close_vs_vwap": 0.25, # Positive (VWAP > 0)
    "price_vs_ema": 0.50   # Positive (EMA > 0)
}

async def run_benchmark():
    system_prompt = SYSTEM
    user_p = user_prompt(
        indicators=MOCK_INDICATORS,
        macro_state=MOCK_STATE,
        sentiment_score=0.75
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_p}
    ]

    print("============================================")
    print("      AI MODEL BENCHMARKING SCORECARD       ")
    print("      Testing Pure Confluence Alignment     ")
    print("============================================\n")

    for model_key in EVALUATION_MODELS:
        try:
            print(f"Testing Model Endpoint: {model_key}...")
            response = await chat_with_reasoning(
                messages=messages,
                model=model_key,
                temperature=0.0,
                enable_reasoning=True,
                max_tokens=1024
            )

            content = response.get("content", "")
            print(f"Response Received:\n{content}\n")
            
            if "BUY" in content:
                print(f"✅ {model_key} SUCCESS: Correctly executed 4/4 directional logic.\n")
            else:
                print(f"❌ {model_key} FAILED: Deflected to HOLD or SELL despite 4/4 Matrix alignment.\n")
                
        except Exception as e:
            print(f"❌ {model_key} CRASHED: API failure -> {str(e)}\n")

if __name__ == "__main__":
    asyncio.run(run_benchmark())
