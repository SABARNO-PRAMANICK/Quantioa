# Terminal 1: Frontend

cd /media/sabarno/HDD-EXT4/Quantioa/frontend && npm run dev

# Terminal 2: Auth service

cd /media/sabarno/HDD-EXT4/Quantioa && uv run uvicorn quantioa.services.auth.main:app --port 8001

# Terminal 3: Gateway

cd /media/sabarno/HDD-EXT4/Quantioa && uv run uvicorn quantioa.services.gateway.main:app --port 8000
