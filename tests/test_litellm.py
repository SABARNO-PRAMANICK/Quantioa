import asyncio
from litellm import Router
import os
from dotenv import load_dotenv

load_dotenv()

openrouter_key = os.getenv("OPENROUTER_API_KEY")

router = Router(
    model_list=[
        {
            "model_name": "test-gemini",
            "litellm_params": {
                "model": "openrouter/google/gemini-3.1-flash-lite-preview",
                "api_key": openrouter_key,
            }
        }
    ]
)

async def test():
    try:
        response = await router.acompletion(
            model="test-gemini",
            messages=[{"role": "user", "content": "Hello"}],
        )
        print("Success:")
        print(response.choices[0].message.content)
    except Exception as e:
        print("Error:")
        print(type(e), str(e))

asyncio.run(test())
