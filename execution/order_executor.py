import asyncio
import logging
import time

import ccxt.pro as ccxtpro

from agents.state import AccountState, TradeSignal
from config import settings
from execution.orderbook import cap_notional_to_depth, depth_notional_within
from store.redis_client import get_redis

logger = logging.getLogger(__name__)

KILL_SWITCH_KEY = "agent:kill_switch"
MAX_RETRIES = 3
MARGIN_BUFFER = 0.90        # pakai maksimal 90% available untuk margin (sisakan untuk fee)
MAX_ENTRY_DEVIATION = 0.03  # tolak order kalau signal.entry melenceng >3% dari harga live (data stale)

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
            await _exchange.set_margin_mode(settings.futures_margin_mode, settings.trading_symbol)
        except Exception as e:
            logger.info("set_margin_mode skipped: %s", e)
    return _exchange


async def is_halted() -> bool:
    redis = await get_redis()
    return bool(await redis.exists(KILL_SWITCH_KEY))


async def _apply_leverage(exchange: ccxtpro.Exchange, requested: int) -> int:
    """Set leverage seandal mungkin dan kembalikan leverage yang BENAR-BENAR aktif.

    Binance menolak set_leverage kalau melebihi plafon simbol (mis. HYPE maks 5x).
    Kita coba requested dulu, lalu fallback ke max plafon simbol, lalu nilai lebih
    rendah. Hanya kembalikan leverage yang set_leverage-nya sukses, supaya sizing
    margin di execute_order memakai angka yang sesungguhnya — mencegah -2019.
    """
    symbol = settings.trading_symbol
    try:
        mkt = exchange.market(symbol)
        max_lev = int((mkt.get("limits", {}).get("leverage", {}) or {}).get("max") or requested)
    except Exception:
        max_lev = requested

    candidates = [requested, max_lev, 5, 3, 1]
    seen = set()
    for lev in candidates:
        lev = max(1, int(lev))
        if lev in seen:
            continue
        seen.add(lev)
        try:
            await exchange.set_leverage(lev, symbol)
            logger.info("Leverage aktif: %dx (%s)", lev, symbol)
            return lev
        except Exception as e:
            logger.warning("set_leverage(%dx) gagal: %s", lev, e)
    logger.warning("Semua set_leverage gagal — asumsi 1x untuk sizing aman")
    return 1


async def execute_order(signal: TradeSignal, position_size: float, leverage: int = 1) -> dict | None:
    if await is_halted():
        return None

    redis = await get_redis()
    symbol = settings.trading_symbol
    lock_key = f"lock:execute:{symbol}"

    # Layer-a: per-symbol execution lock. Prevents two concurrent agent instances
    # (e.g. two containers) from both passing the open_positions check before either
    # has written its fill to Redis (the burst-fill bug that created trades 1–4).
    acquired = await redis.set(lock_key, "1", nx=True, ex=60)
    if not acquired:
        logger.warning("execute_order: lock held for %s — concurrent execution, skipping", symbol)
        return None

    try:
        exchange = await get_exchange()

        # Guard data stale: kalau harga sinyal jauh dari harga pasar live, candle yang
        # dipakai TA ketinggalan zaman → entry/SL/TP tidak valid. Lebih baik skip.
        try:
            ticker = await exchange.fetch_ticker(symbol)
            live_price = float(ticker["last"])
            if signal.entry > 0 and live_price > 0:
                deviation = abs(live_price - signal.entry) / signal.entry
                if deviation > MAX_ENTRY_DEVIATION:
                    logger.error(
                        "Order dibatalkan: signal.entry %.6f melenceng %.1f%% dari harga live %.6f "
                        "(data candle stale) — skip trade",
                        signal.entry, deviation * 100, live_price,
                    )
                    return None
        except Exception as e:
            logger.warning("Cek deviasi harga gagal (%s) — lanjut tanpa guard", e)

        actual_lev = await _apply_leverage(exchange, leverage)

        # Cap size ke yang muat di margin tersedia pada leverage yang benar-benar aktif.
        # Capping hanya mengecilkan posisi → max-loss ≤ target, jadi aman.
        try:
            bal = await exchange.fetch_balance()
            free = float(bal["USDT"].get("free", 0))
        except Exception as e:
            logger.warning("fetch_balance gagal saat sizing: %s", e)
            free = 0.0

        if free > 0 and actual_lev > 0 and signal.entry > 0:
            max_notional = free * MARGIN_BUFFER * actual_lev
            max_size = max_notional / signal.entry
            if position_size > max_size:
                logger.warning(
                    "Cap size %.6f -> %.6f (lev %dx, free $%.2f) untuk cegah -2019",
                    position_size, max_size, actual_lev, free,
                )
                position_size = max_size

        try:
            position_size = float(exchange.amount_to_precision(symbol, position_size))
        except Exception:
            pass
        if position_size <= 0:
            logger.error("Size 0 setelah capping — order dibatalkan (margin tidak cukup)")
            return None

        side = "buy" if signal.action == "LONG" else "sell"

        # Order-book depth guard (T5): never push more than book_depth_max_fraction of the
        # depth available within MAX_ENTRY_DEVIATION; shrink the order or reject outright.
        try:
            book = await exchange.fetch_order_book(symbol)
            levels = book["asks"] if side == "buy" else book["bids"]
            ref = float(levels[0][0]) if levels else 0.0
            if ref > 0:
                depth = depth_notional_within(levels, ref, MAX_ENTRY_DEVIATION, side)
                intended = position_size * ref
                allowed, reason = cap_notional_to_depth(intended, depth, settings.book_depth_max_fraction)
                if reason:
                    logger.error("Order ditolak: %s (depth $%.2f, intended $%.2f)", reason, depth, intended)
                    return None
                if allowed < intended:
                    new_size = float(exchange.amount_to_precision(symbol, allowed / ref))
                    logger.warning(
                        "Depth guard: shrink size %.6f -> %.6f (intended $%.2f > %.0f%% of depth $%.2f, "
                        "est. slippage if forced ~%.0f bps)",
                        position_size, new_size, intended, settings.book_depth_max_fraction * 100,
                        depth, (intended / depth) * 100 if depth else 0,
                    )
                    position_size = new_size
                    if position_size <= 0:
                        logger.error("Size 0 setelah depth guard — order dibatalkan")
                        return None
        except Exception as e:
            logger.warning("Depth guard dilewati (%s) — lanjut tanpa guard", e)

        for attempt in range(MAX_RETRIES):
            try:
                filled = await _place_entry(exchange, symbol, side, position_size)
                if filled:
                    return filled
            except Exception:
                if attempt == MAX_RETRIES - 1:
                    raise
                await asyncio.sleep(2 ** attempt)
        return None

    finally:
        try:
            await redis.delete(lock_key)
        except Exception:
            pass


async def _place_entry(exchange: ccxtpro.Exchange, symbol: str, side: str, size: float) -> dict | None:
    """Place the entry order. ENTRY_ORDER_TYPE=limit_postonly tries a maker (post-only)
    limit at the top of book with a short timeout, then falls back to market on non-fill.
    Default is market."""
    if settings.entry_order_type == "limit_postonly":
        try:
            book = await exchange.fetch_order_book(symbol)
            # Join the near side so the order is post-only (maker): buy at best bid, sell at best ask.
            px = float(book["bids"][0][0]) if side == "buy" else float(book["asks"][0][0])
            order = await exchange.create_order(
                symbol, "limit", side, size, px, {"postOnly": True, "reduceOnly": False},
            )
            deadline = time.time() + settings.entry_limit_timeout_seconds
            while time.time() < deadline:
                st = await exchange.fetch_order(order["id"], symbol)
                if st["status"] == "closed":
                    return st
                await asyncio.sleep(1)
            try:
                await exchange.cancel_order(order["id"], symbol)
            except Exception:
                pass
            logger.info("post-only limit tidak terisi dalam %.0fs — fallback ke market",
                        settings.entry_limit_timeout_seconds)
        except Exception as e:
            logger.warning("maker entry gagal (%s) — fallback ke market", e)

    order = await exchange.create_market_order(symbol, side, size, params={"reduceOnly": False})
    for _ in range(10):
        st = await exchange.fetch_order(order["id"], symbol)
        if st["status"] == "closed":
            return st
        await asyncio.sleep(1)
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


async def fetch_funding_paid(symbol: str, since_ms: int) -> float:
    """Funding paid by the position since `since_ms` (T5). Positive = net cost (equity
    down), negative = net received. ccxt funding history 'amount' is the income to the
    account (positive = received), so cost = -sum(amount). Degrades to 0.0 on failure."""
    exchange = await get_exchange()
    try:
        rows = await exchange.fetch_funding_history(symbol, since=since_ms)
        received = sum(float(r.get("amount") or 0.0) for r in rows)
        return -received
    except Exception as e:
        logger.warning("fetch_funding_paid gagal (%s) — asumsi 0", e)
        return 0.0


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
