"""Usage: python -m backtest.data_collector --symbol BTCUSDT --timeframe 1h --start 2024-01-01 --end 2024-12-31"""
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


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--timeframe", default="1h")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--exchange", default=None, help="Exchange ID (default: from .env EXCHANGE setting)")
    args = p.parse_args()
    asyncio.run(collect(args.symbol, args.timeframe, args.start, args.end, args.exchange))
