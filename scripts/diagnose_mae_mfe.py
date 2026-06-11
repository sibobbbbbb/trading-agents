"""MAE/MFE diagnostic script (LOSS_DIAGNOSIS_AND_FIX_PLAN.md — D2).

Read-only against PostgreSQL and Binance public REST. No API key required.

Usage (run on Azure VM or locally with tunnel):
    DIAG_DATABASE_URL=postgresql://trader:trader@localhost:5432/trading \
    DIAG_REDIS_URL=redis://localhost:6379 \
    python scripts/diagnose_mae_mfe.py

Output: tab-separated MAE/MFE table + interpretation against D2 table in the plan.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone

import asyncpg
import httpx

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
DB_URL = os.environ.get(
    "DIAG_DATABASE_URL",
    "postgresql://trader:trader@localhost:5432/trading",
)
REDIS_URL = os.environ.get("DIAG_REDIS_URL", "redis://localhost:6379")
BINANCE_BASE = "https://fapi.binance.com"  # USDⓈ-M futures public REST (no key)
SYMBOL = "HYPEUSDT"

# ---------------------------------------------------------------------------
# Database helpers (read-only)
# ---------------------------------------------------------------------------
TRADES_QUERY = """
SELECT
    t.id, t.direction, t.entry_price, t.exit_price, t.stop_loss, t.take_profit,
    t.position_size, t.pnl_usdt, t.pnl_pct,
    t.entry_time, t.exit_time, t.exit_reason, t.run_mode
FROM trades t
WHERE t.exit_time IS NOT NULL
  AND t.entry_time IS NOT NULL
  AND ABS(t.entry_price - t.stop_loss) > 0
ORDER BY t.entry_time
"""


async def fetch_closed_trades(conn: asyncpg.Connection) -> list[dict]:
    rows = await conn.fetch(TRADES_QUERY)
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Redis 1m candle lookup (rolling window, read-only)
# ---------------------------------------------------------------------------
async def fetch_1m_from_redis(
    symbol: str,
    start_ms: int,
    end_ms: int,
) -> list[dict] | None:
    """Try to read 1m candles from the Redis rolling window.
    Returns None if the window doesn't cover the requested range (fall back to REST)."""
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url(REDIS_URL)
        raw = await r.lrange(f"ohlcv:{symbol}:1m", 0, -1)
        await r.aclose()
        if not raw:
            return None
        candles = [json.loads(b) for b in raw]
        # Check coverage: candles are stored oldest-first
        first_ts = datetime.fromisoformat(candles[0]["open_time"]).timestamp() * 1000
        last_ts  = datetime.fromisoformat(candles[-1]["open_time"]).timestamp() * 1000
        if first_ts <= start_ms and last_ts >= end_ms:
            # Filter to the requested window
            return [
                c for c in candles
                if start_ms
                   <= datetime.fromisoformat(c["open_time"]).timestamp() * 1000
                   <= end_ms
            ]
        return None  # window doesn't cover the trade period
    except Exception as e:
        print(f"  [WARN] Redis 1m lookup failed: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# Binance 1m OHLCV fetch (public, no key, USDⓈ-M futures)
# ---------------------------------------------------------------------------
async def fetch_1m_from_binance(
    client: httpx.AsyncClient,
    symbol: str,
    start_ms: int,
    end_ms: int,
) -> list[dict]:
    """Fetch all 1m candles between start_ms and end_ms, paginating in
    1 000-candle chunks (Binance limit)."""
    candles: list[dict] = []
    cursor = start_ms
    while cursor < end_ms:
        params = {
            "symbol": symbol,
            "interval": "1m",
            "startTime": cursor,
            "endTime": end_ms,
            "limit": 1000,
        }
        try:
            r = await client.get(
                f"{BINANCE_BASE}/fapi/v1/klines", params=params, timeout=20
            )
            r.raise_for_status()
            batch = r.json()
        except Exception as e:
            print(f"  [WARN] Binance fetch error: {e}", file=sys.stderr)
            break
        if not batch:
            break
        for k in batch:
            candles.append(
                {
                    "open_time_ms": k[0],
                    "open":  float(k[1]),
                    "high":  float(k[2]),
                    "low":   float(k[3]),
                    "close": float(k[4]),
                }
            )
        last_ts = batch[-1][0]
        if last_ts <= cursor:
            break
        cursor = last_ts + 60_000
    return candles


async def fetch_1m_candles(
    client: httpx.AsyncClient,
    symbol: str,
    start_ms: int,
    end_ms: int,
) -> list[dict]:
    """Try Redis first; fall back to Binance public REST."""
    from_redis = await fetch_1m_from_redis(symbol, start_ms, end_ms)
    if from_redis is not None:
        print(f"    [cache] Redis covered the window ({len(from_redis)} candles)", file=sys.stderr)
        return from_redis
    print(f"    [REST] Fetching from Binance...", file=sys.stderr)
    return await fetch_1m_from_binance(client, symbol, start_ms, end_ms)


# ---------------------------------------------------------------------------
# MAE/MFE computation
# ---------------------------------------------------------------------------
def compute_mae_mfe(
    direction: str,
    entry: float,
    stop_loss: float,
    candles: list[dict],
) -> dict:
    """Maximum Adverse Excursion and Maximum Favorable Excursion in R-multiples.

    1 R = abs(entry - stop_loss).
    LONG:  adverse = price falling below entry; favorable = price rising above entry.
    SHORT: adverse = price rising above entry;  favorable = price falling below entry.
    """
    r_unit = abs(entry - stop_loss)
    if r_unit == 0 or not candles:
        return {"mae_r": None, "mfe_r": None, "candle_count": len(candles)}

    mae = 0.0
    mfe = 0.0
    for c in candles:
        if direction == "LONG":
            adverse = entry - c["low"]
            favor   = c["high"] - entry
        else:  # SHORT
            adverse = c["high"] - entry
            favor   = entry - c["low"]
        if adverse > mae:
            mae = adverse
        if favor > mfe:
            mfe = favor

    return {
        "mae_r": round(mae / r_unit, 3),
        "mfe_r": round(mfe / r_unit, 3),
        "candle_count": len(candles),
    }


def interpret(mae_r: float | None, mfe_r: float | None) -> str:
    """Map MAE/MFE pattern to the D2 interpretation table from the plan."""
    if mae_r is None or mfe_r is None:
        return "INSUFFICIENT_DATA"
    # Price immediately adverse with no favorable excursion → wrong direction at entry
    if mae_r >= 0.9 and mfe_r < 0.5:
        return "S2/S3 — adverse immediately, near-zero MFE → late entry or wrong direction"
    # Direction was right but price reversed back through stop
    if mfe_r >= 1.0 and mae_r >= 0.9:
        return "S1/S5 — MFE>1R but trade still lost → stops too tight / TP too far"
    # Good direction, stop never really threatened
    if mfe_r >= 1.0 and mae_r < 0.5:
        return "S1 — favorable move present but TP never reached; exit reason unclear"
    # Mix
    if mae_r >= 0.9:
        return "S2/S3 — heavy adverse excursion early"
    if mfe_r < 0.3:
        return "S2 — MFE near zero; signals may be genuinely wrong"
    return "MIXED — partial adverse + partial favorable; examine individually"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
async def main() -> None:
    print(f"Connecting to DB...", file=sys.stderr)
    conn = await asyncpg.connect(DB_URL)
    trades = await fetch_closed_trades(conn)
    await conn.close()
    print(f"Found {len(trades)} closed trades.\n", file=sys.stderr)

    col_w = 120
    header = (
        f"{'ID':>4}  {'Dir':>5}  {'Entry':>7}  {'SL':>7}  {'TP':>7}  "
        f"{'R':>5}  {'PnL%':>7}  {'Hold_h':>6}  "
        f"{'MAE_R':>6}  {'MFE_R':>6}  {'#cndl':>5}  Interpretation"
    )
    print(header)
    print("-" * len(header))

    results = []

    async with httpx.AsyncClient() as client:
        for t in trades:
            entry      = float(t["entry_price"])
            sl         = float(t["stop_loss"])
            tp         = float(t["take_profit"])
            r_unit     = abs(entry - sl)
            pnl_pct    = float(t["pnl_pct"] or 0) * 100

            entry_time = t["entry_time"]
            exit_time  = t["exit_time"]
            if entry_time.tzinfo is None:
                entry_time = entry_time.replace(tzinfo=timezone.utc)
            if exit_time.tzinfo is None:
                exit_time = exit_time.replace(tzinfo=timezone.utc)

            start_ms = int(entry_time.timestamp() * 1000)
            end_ms   = int(exit_time.timestamp() * 1000)
            hold_h   = (exit_time - entry_time).total_seconds() / 3600

            # Skip sub-minute artefacts (burst fills on May 30)
            if hold_h < 0.02:
                row = {
                    "id": t["id"], "direction": t["direction"],
                    "entry": entry, "sl": sl, "tp": tp, "r_unit": r_unit,
                    "pnl_pct": pnl_pct, "hold_h": hold_h,
                    "mae_r": "SKIP", "mfe_r": "SKIP", "candle_count": 0,
                    "interp": "ARTEFACT — lasted <1 min, burst-fill bug",
                }
            else:
                print(
                    f"  Trade {t['id']} {t['direction']} {hold_h:.1f}h...",
                    file=sys.stderr,
                )
                candles   = await fetch_1m_candles(client, SYMBOL, start_ms, end_ms)
                excursion = compute_mae_mfe(t["direction"], entry, sl, candles)
                interp    = interpret(excursion["mae_r"], excursion["mfe_r"])
                row = {
                    "id": t["id"], "direction": t["direction"],
                    "entry": entry, "sl": sl, "tp": tp, "r_unit": r_unit,
                    "pnl_pct": pnl_pct, "hold_h": hold_h,
                    "mae_r": excursion["mae_r"],
                    "mfe_r": excursion["mfe_r"],
                    "candle_count": excursion["candle_count"],
                    "interp": interp,
                }
            results.append(row)
            print(
                f"{row['id']:>4}  {row['direction']:>5}  {entry:>7.3f}  {sl:>7.3f}  "
                f"{tp:>7.3f}  {r_unit:>5.3f}  {pnl_pct:>7.3f}%  "
                f"{hold_h:>6.2f}h  {str(row['mae_r']):>6}  {str(row['mfe_r']):>6}  "
                f"{row['candle_count']:>5}  {row['interp']}"
            )

    # Aggregate summary
    real = [r for r in results if isinstance(r["mae_r"], float)]
    print(f"\n=== D2 AGGREGATE (n={len(real)} substantive trades) ===")
    if real:
        avg_mae = sum(r["mae_r"] for r in real) / len(real)
        avg_mfe = sum(r["mfe_r"] for r in real) / len(real)
        any_mfe_gt1 = sum(1 for r in real if r["mfe_r"] >= 1.0)
        all_mae_gt1 = sum(1 for r in real if r["mae_r"] >= 1.0)
        print(f"  Average MAE: {avg_mae:.3f}R")
        print(f"  Average MFE: {avg_mfe:.3f}R")
        print(f"  Trades where MFE >= 1R (direction was right): {any_mfe_gt1}/{len(real)}")
        print(f"  Trades where MAE >= 1R (hit stop): {all_mae_gt1}/{len(real)}")
        print()
        print("Primary signature: see LOSS_DIAGNOSIS_AND_FIX_PLAN.md Table §2")
        if avg_mfe >= 1.0 and avg_mae >= 1.0:
            print("  -> S1/S5: right direction, stopped out. Fix: F1+F2")
        elif avg_mae >= 0.9 and avg_mfe < 0.5:
            print("  -> S2/S3: adverse immediately. Fix: F3")
        elif avg_mfe < 0.3:
            print("  -> S2: signals wrong. Fix: F5 (invert test) before anything else")


if __name__ == "__main__":
    asyncio.run(main())
