# Terminal 1: Database (Run this first!)

cd /media/sabarno/HDD-EXT4/Quantioa && docker compose up -d postgres

# Terminal 2: Frontend

cd /media/sabarno/HDD-EXT4/Quantioa/frontend && npm run dev

# Terminal 3: Auth service

cd /media/sabarno/HDD-EXT4/Quantioa && uv run uvicorn quantioa.services.auth.main:app --port 8001

# Terminal 4: Gateway

cd /media/sabarno/HDD-EXT4/Quantioa && uv run uvicorn quantioa.services.gateway.main:app --port 8000
