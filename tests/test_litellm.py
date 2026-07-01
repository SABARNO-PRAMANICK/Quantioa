"""
Manual smoke test for the LLM Router service.

Verifies that the router is reachable and can process a basic chat request.
This replaces the old direct LiteLLM script.
"""

import asyncio
import os
import httpx
from dotenv import load_dotenv

load_dotenv()

async def test_router():
    router_url = os.getenv("LLM_ROUTER_URL", "http://localhost:8000")
    token = os.getenv("LLM_ROUTER_INTERNAL_TOKEN", "")
    
    print(f"Testing LLM Router at: {router_url}")
    
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        
    async with httpx.AsyncClient(base_url=router_url, headers=headers) as client:
        try:
            # 1. Health check
            resp = await client.get("/health")
            print(f"Health Check: HTTP {resp.status_code}")
            print(resp.json())
            print("-" * 40)
            
            if resp.status_code != 200:
                print("Router is not healthy. Exiting.")
                return
            
            # 2. Basic chat
            payload = {
                "messages": [{"role": "user", "content": "Hello, Router. Respond with a single word."}],
                "model": "alpha-generator",
                "temperature": 0.0,
                "enable_reasoning": False
            }
            print(f"Sending chat request to {router_url}/internal/llm/chat-with-reasoning...")
            resp = await client.post("/internal/llm/chat-with-reasoning", json=payload, timeout=20.0)
            
            print(f"Chat Response: HTTP {resp.status_code}")
            if resp.status_code == 200:
                data = resp.json()
                print("Content:", data.get("content"))
                print("Route used:", data.get("route_id"))
            else:
                print("Error Details:", resp.text)
                
        except httpx.RequestError as e:
            print("Error connecting to router. Make sure the 'llm-router' container is running.")
            print(f"Exception: {e}")

if __name__ == "__main__":
    asyncio.run(test_router())
