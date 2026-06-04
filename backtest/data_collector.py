"""Usage:
  OHLCV:   python -m backtest.data_collector --symbol BTCUSDT --timeframe 1h --start 2024-01-01 --end 2024-12-31
  Funding: python -m backtest.data_collector --symbol BTCUSDT --start 2024-01-01 --end 2024-12-31 --funding
"""
import argparse
import asyncio
from datetime import datetime, timezone

import ccxt.async_support as ccxt

from config import settings
from store.postgres import create_tables, get_pool


async def collect(symbol: str, timeframe: str, start: str, end: str, exchange_id: str | None = None) -> None:
    await create_tables()
    pool = await get_pool()
    exchange = getattr(ccxt, exchange_id or settings.exchange)()
    since = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp() * 1000)
    end_ts = int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp() * 1000)

    while since < end_ts:
        rows = await exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        if not rows:
            break
        async with pool.acquire() as conn:
            await conn.executemany(
                """INSERT INTO ohlcv (symbol, timeframe, open_time, open, high, low, close, volume)
                   VALUES ($1,$2,to_timestamp($3/1000.0) AT TIME ZONE 'UTC',$4,$5,$6,$7,$8)
                   ON CONFLICT (symbol, timeframe, open_time) DO NOTHING""",
                [(symbol, timeframe, r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows],
            )
        since = rows[-1][0] + 1
        print(f"Collected up to {datetime.fromtimestamp(since/1000, tz=timezone.utc)}")
        await asyncio.sleep(0.5)

    await exchange.close()
    print("Done.")


async def collect_funding(symbol: str, start: str, end: str, exchange_id: str | None = None) -> None:
    """Pull historical funding rates and upsert into funding_history (T1)."""
    await create_tables()
    pool = await get_pool()
    exchange = getattr(ccxt, exchange_id or settings.exchange)({"options": {"defaultType": "future"}})
    since = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp() * 1000)
    end_ts = int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp() * 1000)

    try:
        while since < end_ts:
            rows = await exchange.fetch_funding_rate_history(symbol, since=since, limit=1000)
            if not rows:
                break
            payload = [
                (symbol, int(r["timestamp"]), float(r["fundingRate"]))
                for r in rows if r.get("fundingRate") is not None
            ]
            async with pool.acquire() as conn:
                await conn.executemany(
                    """INSERT INTO funding_history (symbol, funding_time, funding_rate)
                       VALUES ($1, to_timestamp($2/1000.0) AT TIME ZONE 'UTC', $3)
                       ON CONFLICT (symbol, funding_time) DO NOTHING""",
                    payload,
                )
            since = int(rows[-1]["timestamp"]) + 1
            print(f"Funding collected up to {datetime.fromtimestamp(since/1000, tz=timezone.utc)}")
            await asyncio.sleep(0.5)
    finally:
        await exchange.close()
    print("Done.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--timeframe", default="1h")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--exchange", default=None, help="Exchange ID (default: from .env EXCHANGE setting)")
    p.add_argument("--funding", action="store_true", help="Collect funding rate history instead of OHLCV")
    args = p.parse_args()
    if args.funding:
        asyncio.run(collect_funding(args.symbol, args.start, args.end, args.exchange))
    else:
        asyncio.run(collect(args.symbol, args.timeframe, args.start, args.end, args.exchange))
