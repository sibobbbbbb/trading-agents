"""TASK D1 (LOSS_DIAGNOSIS_AND_FIX_PLAN.md) — pull the authoritative trade ledger.

The local Postgres `trades` table is empty (close-recording never succeeded during the
May live run), so the exchange itself is the only honest ledger. This script is strictly
READ-ONLY: fills, order history, algo-order history, and funding — no order placement,
no cancels, no transfers. Raw responses are dumped to docs/diagnosis/*.json so every
later analysis step (D2–D5) replays from disk instead of re-hitting the exchange.

Run inside the compose network (image has ccxt + .env):
    docker compose run --rm --no-deps agent python scripts/diagnose_pull_ledger.py
"""
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import ccxt.pro as ccxtpro

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import settings  # noqa: E402

SINCE = int(datetime(2026, 5, 1, tzinfo=timezone.utc).timestamp() * 1000)
OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "diagnosis"


async def fetch_all_my_trades(exchange, symbol: str, since: int) -> list[dict]:
    """Page through userTrades (1000/page) until the window is exhausted."""
    out: list[dict] = []
    cursor = since
    while True:
        batch = await exchange.fetch_my_trades(symbol, since=cursor, limit=1000)
        if not batch:
            break
        out.extend(batch)
        last_ts = batch[-1]["timestamp"]
        if len(batch) < 1000 or last_ts is None or last_ts <= cursor:
            break
        cursor = last_ts + 1
    return out


async def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    exchange = ccxtpro.binance({
        "apiKey": settings.exchange_api_key,
        "secret": settings.exchange_api_secret,
        "options": {"defaultType": "future"},
    })
    if settings.exchange_testnet:
        exchange.set_sandbox_mode(True)
    symbol = settings.trading_symbol
    try:
        fills = await fetch_all_my_trades(exchange, symbol, SINCE)
        print(f"fills: {len(fills)}")

        try:
            orders = await exchange.fetch_orders(symbol, since=SINCE, limit=1000)
        except Exception as e:
            print(f"fetch_orders failed ({e}) — continuing without order history")
            orders = []
        print(f"orders: {len(orders)}")

        # Conditional SL/TP moved to the Algo endpoint on 2025-12-09; history lives
        # in a separate namespace from regular orders, so try it independently.
        try:
            algo = await exchange.fapiPrivateGetAlgoHistoricalOrders(
                {"symbol": symbol, "startTime": SINCE, "limit": 1000}
            )
        except Exception as e:
            print(f"algo order history failed ({e}) — continuing without it")
            algo = []
        print(f"algo orders: {len(algo) if isinstance(algo, list) else 'raw'}")

        try:
            funding = await exchange.fetch_funding_history(symbol, since=SINCE, limit=1000)
        except Exception as e:
            print(f"fetch_funding_history failed ({e}) — continuing without it")
            funding = []
        print(f"funding rows: {len(funding)}")

        try:
            income = await exchange.fapiPrivateGetIncome(
                {"startTime": SINCE, "limit": 1000}
            )
        except Exception as e:
            print(f"income history failed ({e}) — continuing without it")
            income = []
        print(f"income rows: {len(income) if isinstance(income, list) else 'raw'}")

        (OUT_DIR / "raw_fills.json").write_text(json.dumps(fills, indent=1, default=str))
        (OUT_DIR / "raw_orders.json").write_text(json.dumps(orders, indent=1, default=str))
        (OUT_DIR / "raw_algo_orders.json").write_text(json.dumps(algo, indent=1, default=str))
        (OUT_DIR / "raw_funding.json").write_text(json.dumps(funding, indent=1, default=str))
        (OUT_DIR / "raw_income.json").write_text(json.dumps(income, indent=1, default=str))
        print(f"saved to {OUT_DIR}")
    finally:
        await exchange.close()


if __name__ == "__main__":
    asyncio.run(main())
