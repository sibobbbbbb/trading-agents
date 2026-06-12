# Runbook — Pause and Resume

> **Repo:** crypto-agents
> **VM:** Azure (SSH tunnel to localhost:5432 → Postgres, localhost:6379 → Redis)
> **Docker Compose services:** `agent`, `redis`, `postgres`, `prometheus`, `grafana`
> **Named volumes:** `redis_data`, `postgres_data`, `grafana_data`

---

## PAUSE (VM cost-saving)

### Pre-pause checklist

Run these checks **before** touching the VM. Do not deallocate until all pass.

```bash
# 1. Confirm kill switch is SET (value "2" when set by POST /agent/halt)
docker compose exec redis redis-cli GET "agent:kill_switch"

# 2. Confirm no open positions in Redis
docker compose exec redis redis-cli GET "position:HYPEUSDT"
# Expected: (nil) — or confirm the position shown is closed on the exchange

# 3. Confirm agent container is not running
docker compose ps agent
# Expected: status = exited or service not running

# 4. Confirm closed-trade count in Postgres (sanity baseline before dump)
docker compose exec postgres psql -U trader -d trading \
  -c "SELECT COUNT(*) FROM trades WHERE exit_time IS NOT NULL;"
# Expected: >= 12 (the minimum from the diagnosis session)
```

If the open-position check shows a live position that is NOT confirmed closed
on the exchange, close it manually on Binance Testnet before proceeding.

---

### Backup sequence

#### Postgres dump

```bash
# On the VM — creates a timestamped plain-SQL dump in the current directory
docker compose exec postgres pg_dump -U trader trading \
  > trading_$(date +%Y%m%d_%H%M%S).sql

# Copy to local machine (run from local terminal)
scp user@<vm-ip>:~/trading_*.sql ./backups/
```

The dump contains all tables: `trades`, `signal_attribution`, `agent_decisions`,
`decision_audit`, `ohlcv`, `sentiment_cache`, `funding_history`. It is the only
durable record of live trade history — **do not skip this step**.

#### Redis dump

```bash
# Flush the in-memory dataset to disk
docker compose exec redis redis-cli SAVE

# Extract the RDB file before stopping containers
docker compose cp redis:/data/dump.rdb redis_$(date +%Y%m%d_%H%M%S).rdb

# Copy to local machine (run from local terminal)
scp user@<vm-ip>:~/redis_*.rdb ./backups/
```

The RDB contains position state, kill switch flag, and rolling OHLCV cache.
Less critical than the Postgres dump (all durable records are in Postgres) but
restoring it avoids a cold-start state on the first cycle back.

---

### Stop containers

```bash
# Stop all services gracefully — named volumes are preserved
docker compose down
```

What is safe to destroy vs what must survive:

| Resource | Safe to destroy? | Notes |
|----------|-----------------|-------|
| Container instances | Yes | `docker compose down` removes them; `up -d` recreates from image |
| `redis_data` volume | **No** (unless RDB was backed up) | Contains position state |
| `postgres_data` volume | **No** (unless SQL dump was taken) | Contains all trade history |
| `grafana_data` volume | Yes (if dashboards are in source control) | Dashboard JSON not yet committed |
| `.env` file on VM | **No** | Contains API keys and all runtime config |

Do **not** run `docker volume rm redis_data` or `docker volume rm postgres_data`
unless you have a confirmed off-VM backup and have verified it restores cleanly.

---

### Deallocate the Azure VM

```bash
# Azure CLI — stops compute billing; disk billing continues (~$2–5/month for SSD)
az vm deallocate --resource-group <rg-name> --name <vm-name>
```

Or via the Azure portal: Virtual Machines → select VM → Stop (Deallocate).

**Deallocated state:** CPU and RAM billing stops. The managed disk and its data
(including Docker named volumes) persist. The VM can be restarted from the
portal or CLI without reinstalling anything.

Do **not** delete the VM or its attached disk — that would destroy the Docker
volumes even if they were not explicitly removed by `docker volume rm`.

---

## RESUME

### 1. Start the VM

```bash
# Azure CLI
az vm start --resource-group <rg-name> --name <vm-name>
```

Or via the Azure portal: Virtual Machines → select VM → Start.
Wait for the VM to report Running status (usually 60–90 seconds).

---

### 2. Start infrastructure services first

```bash
# Start Postgres and Redis only — do NOT start the agent yet
docker compose up -d postgres redis

# Confirm both are healthy before proceeding
docker compose ps postgres redis
# Expected: both show status = Up
```

---

### 3. Restore from backup (only if volumes were lost)

Skip this section if the volumes survived (they should after a normal deallocate/start cycle).

#### Restore Postgres

```bash
# Drop and recreate the database, then restore from dump
docker compose exec postgres psql -U trader \
  -c "DROP DATABASE IF EXISTS trading; CREATE DATABASE trading;"

docker compose exec -T postgres psql -U trader trading \
  < trading_20XXXXXX_XXXXXX.sql
```

#### Restore Redis

```bash
# Stop Redis, overwrite the RDB file, then restart
docker compose stop redis

docker compose cp redis_20XXXXXX_XXXXXX.rdb redis:/data/dump.rdb

docker compose start redis
```

---

### 4. Integrity check

```bash
# Closed-trade count — expected >= 12
docker compose exec postgres psql -U trader -d trading \
  -c "SELECT COUNT(*) FROM trades WHERE exit_time IS NOT NULL;"

# Most recent 3 trades
docker compose exec postgres psql -U trader -d trading \
  -c "SELECT id, direction, entry_price, exit_time, pnl_usdt \
      FROM trades ORDER BY id DESC LIMIT 3;"

# Kill switch state — should still be set from before the pause
docker compose exec redis redis-cli GET "agent:kill_switch"
```

If the trades count is 0, the volume was lost — restore from backup before
continuing. Do not start the agent until the trade history is confirmed intact.

---

### 5. Verify environment before starting the agent

```bash
# On the VM — confirm the three critical vars are correct
grep -E "^(RUN_MODE|RISK_PROFILE|EXCHANGE_TESTNET)" .env
```

Required values before any agent start:
```
RUN_MODE=paper
RISK_PROFILE=validation
EXCHANGE_TESTNET=true
```

If any of these differ, fix `.env` before proceeding.

```bash
# Optional: run the preflight script for a full sanity check
python -m scripts.preflight_resume
# Expected output: all items PASS
```

---

### 6. Start remaining services

```bash
# Start monitoring (non-critical)
docker compose up -d prometheus grafana

# Start the agent LAST, after all checks pass
docker compose up -d agent

# Confirm clean startup
docker compose logs -f agent --tail=50
```

The agent starts with the kill switch still set from before the pause. To
resume signal generation, clear it via the API:

```bash
curl -X POST http://localhost:8000/agent/resume
```

Or directly in Redis:

```bash
docker compose exec redis redis-cli DEL "agent:kill_switch"
```

**Only clear the kill switch after:**
1. Confirming no open positions remain from before the pause.
2. Confirming `RISK_PROFILE=validation` and `RUN_MODE=paper`.
3. If resuming strategy development (not just infrastructure), reading
   [PROJECT_STATUS.md](../PROJECT_STATUS.md) §4 (Reopening Conditions) first.

---

## Appendix — Postgres tunnel port note

The `postgres` container exposes its port on Docker's internal network only —
there is no host port mapping in `docker-compose.yml`. Local scripts (running
on the developer's machine) that need to connect use an SSH tunnel:

```bash
# Forward local port 5433 to Postgres inside the VM
ssh -L 5433:localhost:5432 user@<vm-ip> -N -f

# Then connect via:
# postgresql://trader:trader@localhost:5433/trading
```

**Known issue:** An `InvalidPasswordError` was observed during the C1b.2
session (2026-06-12) when connecting via this tunnel, despite
`docker-compose.yml` specifying `POSTGRES_PASSWORD: trader`. To diagnose:

```bash
# On the VM — test the connection directly from inside the container
docker compose exec postgres psql -U trader -d trading -c "SELECT 1;"
```

If this fails, the running container's password diverged from the compose file.
Fix:

```bash
# Reset the Postgres user password without destroying data
docker compose exec postgres psql -U postgres \
  -c "ALTER USER trader WITH PASSWORD 'trader';"
```

If `ALTER USER` also fails (postgres superuser is locked), the cleanest fix is:

```bash
docker compose down postgres
docker volume rm crypto-agents_postgres_data   # WARNING: destroys all trade data
# Restore from backup dump after bringing postgres back up
docker compose up -d postgres
```

Always back up first.
