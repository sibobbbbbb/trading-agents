import asyncio

import ccxt.pro as ccxtpro

from agents.state import TradeSignal, AccountState
from config import settings
from store.redis_client import get_redis

KILL_SWITCH_KEY = "agent:kill_switch"
MAX_RETRIES = 3

_exchange: ccxtpro.Exchange | None = None


async def get_exchange() -> ccxtpro.Exchange:
    global _exchange
    if _exchange is None:
        exchange_class = getattr(ccxtpro, settings.exchange)
        _exchange = exchange_class({
            "apiKey": settings.exchange_api_key,
            "secret": settings.exchange_api_secret,
            "enableRateLimit": True,
            "options": {"defaultType": "future"},
        })
        if settings.exchange_testnet:
            _exchange.set_sandbox_mode(True)
        await _exchange.load_markets()
        try:
            await _exchange.set_leverage(settings.futures_leverage, settings.trading_symbol)
        except Exception:
            pass  # beberapa exchange tidak support set_leverage via API
        try:
            await _exchange.set_margin_mode(settings.futures_margin_mode, settings.trading_symbol)
        except Exception:
            pass  # sudah di-set atau tidak diperlukan
    return _exchange


async def is_halted() -> bool:
    redis = await get_redis()
    return bool(await redis.exists(KILL_SWITCH_KEY))


async def execute_order(signal: TradeSignal, position_size: float, leverage: int = 1) -> dict | None:
    if await is_halted():
        return None
    exchange = await get_exchange()
    try:
        await exchange.set_leverage(leverage, settings.trading_symbol)
    except Exception:
        pass  # kalau set_leverage gagal, lanjut pakai leverage exchange saat ini
    side = "buy" if signal.action == "LONG" else "sell"
    for attempt in range(MAX_RETRIES):
        try:
            order = await exchange.create_market_order(
                settings.trading_symbol, side, position_size,
                params={"reduceOnly": False},
            )
            for _ in range(10):
                status = await exchange.fetch_order(order["id"], settings.trading_symbol)
                if status["status"] == "closed":
                    return status
                await asyncio.sleep(1)
        except Exception:
            if attempt == MAX_RETRIES - 1:
                raise
            await asyncio.sleep(2 ** attempt)
    return None


def _get_min_notional(exchange: ccxtpro.Exchange) -> float:
    try:
        market = exchange.market(settings.trading_symbol)
        for f in market.get("info", {}).get("filters", []):
            if f.get("filterType") == "MIN_NOTIONAL":
                return float(f.get("notional", 1.0))
    except Exception:
        pass
    return 1.0


async def fetch_account_state() -> AccountState:
    exchange = await get_exchange()
    balance = await exchange.fetch_balance()
    usdt = balance["USDT"]

    # Cek posisi terbuka di futures
    try:
        positions = await exchange.fetch_positions([settings.trading_symbol])
        # ccxt normalizes symbol to unified format (e.g. "HYPE/USDT:USDT"), so we
        # don't filter by symbol here — fetch_positions already scoped to our symbol.
        open_pos = sum(
            1 for p in positions
            if abs(float(p.get("contracts", 0) or 0)) > 0
        )
    except Exception:
        open_pos = 0

    return AccountState(
        total_equity_usdt=float(usdt.get("total", 0)),
        available_balance_usdt=float(usdt.get("free", 0)),
        daily_pnl_pct=0.0,
        open_positions=open_pos,
        exchange_min_notional=_get_min_notional(exchange),
    )


async def close_all_positions() -> list[dict]:
    """Market-close semua posisi terbuka dan hapus record Redis."""
    exchange = await get_exchange()
    redis = await get_redis()

    positions = await exchange.fetch_positions([settings.trading_symbol])
    open_pos = [p for p in positions if abs(float(p.get("contracts", 0) or 0)) > 0]

    results = []
    for p in open_pos:
        contracts = float(p.get("contracts", 0) or 0)
        side = p.get("side", "")
        close_side = "sell" if side == "long" else "buy"
        symbol = p.get("symbol", settings.trading_symbol)
        size = abs(contracts)
        order = await exchange.create_market_order(
            symbol, close_side, size,
            params={"reduceOnly": True},
        )
        results.append({
            "symbol": symbol,
            "side": side,
            "size": size,
            "order_id": order.get("id"),
        })

    await redis.delete(f"position:{settings.trading_symbol}")
    return results


async def fetch_market_context() -> dict:
    """Current funding rate and open interest for the trading symbol.
    Any failure degrades to 0.0 so a data gap never blocks a cycle."""
    exchange = await get_exchange()
    ctx = {"funding_rate": 0.0, "open_interest": 0.0}
    try:
        fr = await exchange.fetch_funding_rate(settings.trading_symbol)
        ctx["funding_rate"] = float(fr.get("fundingRate") or 0.0)
    except Exception:
        pass
    try:
        oi = await exchange.fetch_open_interest(settings.trading_symbol)
        ctx["open_interest"] = float(
            oi.get("openInterestAmount")
            or oi.get("openInterestValue")
            or (oi.get("info") or {}).get("openInterest")
            or 0.0
        )
    except Exception:
        pass
    return ctx
