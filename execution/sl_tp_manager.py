import asyncio
import json
import logging
from datetime import datetime, timezone

from agents.state import TradeSignal
from config import settings
from execution.order_executor import get_exchange
from store.postgres import get_pool
from store.redis_client import get_redis

logger = logging.getLogger(__name__)

POSITION_KEY_PREFIX = "position"
POLL_INTERVAL = 20  # detik — software SL/TP cek harga setiap interval ini


async def _place_protective_leg(
    exchange, order_type: str, close_side: str, size: float, trigger: float
) -> bool:
    """Pasang satu leg proteksi (STOP_MARKET / TAKE_PROFIT_MARKET) di Binance.

    Coba beberapa strategi berurutan karena akun berbeda menerima format berbeda:
    1. closePosition=True + MARK_PRICE  ← cara kanonik Binance (sama dgn tombol SL/TP di UI)
    2. closePosition=True               ← tanpa workingType kalau ditolak
    3. reduceOnly + quantity + MARK_PRICE
    4. reduceOnly + quantity
    Return True kalau salah satu strategi berhasil.
    """
    strategies = [
        # Portfolio Margin conditional (papi /um/conditional/order) — fix untuk -4120
        # "use the Algo Order API". Akun subaccount PM menolak conditional di fapi biasa.
        {"stopPrice": trigger, "closePosition": True, "workingType": "MARK_PRICE", "portfolioMargin": True},
        {"stopPrice": trigger, "reduceOnly": True, "portfolioMargin": True},
        # Futures biasa (fapi) — untuk akun non-PM.
        {"stopPrice": trigger, "closePosition": True, "workingType": "MARK_PRICE"},
        {"stopPrice": trigger, "closePosition": True},
        {"stopPrice": trigger, "reduceOnly": True, "workingType": "MARK_PRICE"},
        {"stopPrice": trigger, "reduceOnly": True},
    ]
    for params in strategies:
        try:
            # amount diabaikan ccxt kalau closePosition diset; dipakai kalau reduceOnly.
            await exchange.create_order(
                settings.trading_symbol, order_type, close_side, size, None, params
            )
            return True
        except Exception as e:
            logger.warning("native %s gagal (%s): %s",
                           order_type, "+".join(k for k in params if k != "stopPrice"), e)
    return False


async def _verify_native(exchange) -> int:
    """Hitung jumlah conditional order (SL/TP) yang benar-benar aktif di exchange.
    Cek endpoint futures biasa DAN Portfolio Margin (conditional PM tidak muncul di
    fetch_open_orders biasa), lalu ambil yang terbanyak."""
    def _count(orders) -> int:
        n = 0
        for o in orders or []:
            otype = (o.get("type") or "").upper()
            info_type = (o.get("info", {}).get("type") or o.get("info", {}).get("strategyType") or "").upper()
            if any("STOP" in t or "TAKE_PROFIT" in t for t in (otype, info_type)):
                n += 1
        return n

    counts = []
    for params in ({}, {"portfolioMargin": True}):
        try:
            orders = await exchange.fetch_open_orders(settings.trading_symbol, params=params)
            counts.append(_count(orders))
        except Exception as e:
            logger.debug("verifikasi open orders (%s) gagal: %s", params or "fapi", e)
    return max(counts) if counts else 0


async def attach_sl_tp(signal: TradeSignal, filled_size: float, entry_price: float) -> None:
    """Simpan posisi ke Redis, lalu pasang SL/TP NATIVE di Binance (utama) dengan
    software stop sebagai backup.

    Native order = terdaftar di exchange, tetap dieksekusi Binance walau agent mati.
    Kalau native ditolak (mis. -4120), software stop di monitor_position() yang
    menutup posisi via MARKET order saat harga menembus level (butuh agent hidup).
    """
    # Anchor SL/TP ke harga FILL sebenarnya, bukan signal.entry. Signal.entry bisa
    # beda jauh dari fill (slippage / data candle stale), dan kalau SL/TP dipasang
    # dari signal.entry yang melenceng, software stop bisa langsung trigger.
    sl_frac = abs(signal.entry - signal.stop_loss) / signal.entry if signal.entry else 0.0
    tp_frac = abs(signal.take_profit - signal.entry) / signal.entry if signal.entry else 0.0
    if signal.action == "LONG":
        stop_loss = entry_price * (1 - sl_frac)
        take_profit = entry_price * (1 + tp_frac)
    else:  # SHORT
        stop_loss = entry_price * (1 + sl_frac)
        take_profit = entry_price * (1 - tp_frac)

    exchange = await get_exchange()
    close_side = "sell" if signal.action == "LONG" else "buy"  # sisi untuk menutup posisi

    sl_ok = await _place_protective_leg(exchange, "STOP_MARKET", close_side, filled_size, stop_loss)
    tp_ok = await _place_protective_leg(exchange, "TAKE_PROFIT_MARKET", close_side, filled_size, take_profit)

    active = await _verify_native(exchange)
    native_protected = sl_ok and tp_ok and active >= 2

    redis = await get_redis()
    pos_data = json.dumps({
        "symbol": settings.trading_symbol,
        "action": signal.action,
        "entry": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "size": filled_size,
        "entry_time": datetime.now(timezone.utc).isoformat(),
        "native_protected": native_protected,
    })
    await redis.set(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}", pos_data)

    if native_protected:
        logger.info(
            "Posisi %s dilindungi NATIVE Binance (SL/TP terdaftar, %d order aktif): "
            "entry=%.6f SL=%.6f TP=%.6f",
            signal.action, active, entry_price, stop_loss, take_profit,
        )
    else:
        logger.warning(
            "Native SL/TP tidak lengkap (sl=%s tp=%s, %d aktif) — SOFTWARE stop backup "
            "(poll %ss): entry=%.6f SL=%.6f TP=%.6f",
            sl_ok, tp_ok, active, POLL_INTERVAL, entry_price, stop_loss, take_profit,
        )


def _breached(action: str, price: float, stop_loss: float, take_profit: float) -> str | None:
    """Return 'STOP_LOSS' / 'TAKE_PROFIT' kalau harga menembus level, selain itu None."""
    if action == "LONG":
        if price <= stop_loss:
            return "STOP_LOSS"
        if price >= take_profit:
            return "TAKE_PROFIT"
    else:  # SHORT
        if price >= stop_loss:
            return "STOP_LOSS"
        if price <= take_profit:
            return "TAKE_PROFIT"
    return None


async def _market_close(exchange, action: str, size: float) -> None:
    """Tutup posisi via MARKET reduceOnly (tipe order ini diterima Binance, beda dgn trigger order)."""
    close_side = "sell" if action == "LONG" else "buy"
    await exchange.create_market_order(
        settings.trading_symbol, close_side, size, params={"reduceOnly": True},
    )


async def _finalize_close(exchange, redis, pos: dict, exit_price: float, on_close_callback) -> None:
    try:
        await exchange.cancel_all_orders(settings.trading_symbol)
    except Exception:
        pass
    await _record_closed_trade(pos, exit_price)
    await redis.delete(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}")
    await on_close_callback(pos, exit_price)


async def monitor_position(on_close_callback) -> None:
    """Poll posisi tiap POLL_INTERVAL detik. Dua peran:
    1) SOFTWARE SL/TP — tutup posisi via market order saat harga menembus SL/TP
       (karena native STOP_MARKET sering ditolak Binance, error -4120).
    2) Deteksi posisi yang ditutup di luar sistem (manual / likuidasi) lalu bookkeeping.
    """
    redis = await get_redis()
    while True:
        raw = await redis.get(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}")
        if raw:
            pos = json.loads(raw)
            try:
                exchange = await get_exchange()
                positions = await exchange.fetch_positions([settings.trading_symbol])
                # ccxt normalizes symbol to unified format — don't filter by symbol,
                # fetch_positions already scoped to our trading symbol.
                is_open = any(
                    abs(float(p.get("contracts", 0) or 0)) > 0
                    for p in positions
                )
                ticker = await exchange.fetch_ticker(settings.trading_symbol)
                price = float(ticker["last"])

                if not is_open:
                    # ditutup di luar sistem (manual / native stop / likuidasi)
                    await _finalize_close(exchange, redis, pos, price, on_close_callback)
                elif pos.get("native_protected"):
                    # Native SL/TP terdaftar di Binance (pakai MARK_PRICE). Jangan
                    # software-close di harga 'last' supaya tidak ke-trigger wick lebih
                    # awal; cukup tunggu Binance eksekusi lalu bookkeeping (is_open=False).
                    pass
                else:
                    hit = _breached(pos["action"], price, pos["stop_loss"], pos["take_profit"])
                    if hit:
                        logger.warning(
                            "Software %s @ %.6f (entry=%.6f SL=%.6f TP=%.6f) — menutup posisi",
                            hit, price, pos["entry"], pos["stop_loss"], pos["take_profit"],
                        )
                        try:
                            await _market_close(exchange, pos["action"], pos["size"])
                        except Exception as e:
                            logger.error("Gagal menutup posisi (software stop): %s", e)
                        else:
                            await _finalize_close(exchange, redis, pos, price, on_close_callback)
            except Exception as e:
                logger.warning("monitor_position error: %s", e)
        await asyncio.sleep(POLL_INTERVAL)


async def _record_closed_trade(pos: dict, exit_price: float) -> None:
    entry, size = pos["entry"], pos["size"]
    pnl = (exit_price - entry) * size if pos["action"] == "LONG" else (entry - exit_price) * size
    pnl_pct = pnl / (entry * size)
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO trades
               (symbol, direction, entry_price, exit_price, stop_loss, take_profit,
                position_size, pnl_usdt, pnl_pct, entry_time, exit_time, run_mode)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
            settings.trading_symbol, pos["action"],
            entry, exit_price, pos["stop_loss"], pos["take_profit"],
            size, pnl, pnl_pct,
            datetime.fromisoformat(pos["entry_time"]),
            datetime.now(timezone.utc), "live",
        )
