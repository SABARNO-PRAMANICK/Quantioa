# Running Quantioa for Daily Development

The Quantioa platform (Database, Redis, Kafka, Backend Microservices, and Frontend) is fully containerized with Docker.

To start the existing system:

```bash
cd /media/sabarno/HDD-EXT4/Quantioa
docker compose up -d
```

## Accessing the Services
- **Frontend Dashboard**: [http://localhost:3000](http://localhost:3000)
- **API Gateway**: [http://localhost:8000](http://localhost:8000)
- **Auth Service**: [http://localhost:8001](http://localhost:8001)

## Helpful Daily Commands

**View logs for a specific service:**
```bash
docker compose logs -f <service_name>
```

**Restart a service after making minor code changes:**
```bash
docker compose restart <service_name>
```

**Rebuild a service after updating dependencies or Dockerfiles:**
```bash
docker compose up -d --build <service_name>
```

---

*(Note: If you ever purge the database volume and need to run fresh migrations, use these commands on the host machine):*
```bash
source .venv/bin/activate
export POSTGRES_URL="postgresql+asyncpg://quantioa:quantioa_dev_pass@localhost:5433/quantioa"
alembic upgrade head
```
