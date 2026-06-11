import asyncio
import hashlib
import hmac
import json
import logging
import time
import urllib.parse
from datetime import datetime, timezone

import httpx

from agents.state import TradeSignal
from config import settings
from execution.order_executor import get_exchange
from store.postgres import get_pool
from store.redis_client import get_redis

logger = logging.getLogger(__name__)

POSITION_KEY_PREFIX = "position"
POLL_INTERVAL = 20  # detik — software SL/TP cek harga setiap interval ini

# Sejak 2025-12-09 Binance memindah conditional order (STOP_MARKET/TAKE_PROFIT_MARKET)
# ke endpoint Algo baru; endpoint /fapi/v1/order lama menolak dgn -4120. ccxt 4.3.89
# belum punya endpoint ini, jadi kita panggil manual (signed).
_FAPI_BASE_LIVE = "https://fapi.binance.com"
_FAPI_BASE_TEST = "https://testnet.binancefuture.com"


async def _signed_request(method: str, path: str, params: dict):
    """Signed Binance Futures REST call (untuk endpoint Algo yg belum ada di ccxt 4.3.89)."""
    base = _FAPI_BASE_TEST if settings.exchange_testnet else _FAPI_BASE_LIVE
    p = {**params, "recvWindow": 5000, "timestamp": int(time.time() * 1000)}
    query = urllib.parse.urlencode(p)
    sig = hmac.new(settings.exchange_api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    url = f"{base}{path}?{query}&signature={sig}"
    headers = {"X-MBX-APIKEY": settings.exchange_api_key}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.request(method, url, headers=headers)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
    return r.json() if r.text else {}


async def _algo_conditional_order(
    exchange, order_type: str, side: str, trigger: float, size: float,
    close_position: bool, working_type: str = "MARK_PRICE",
) -> dict:
    """Pasang conditional order via endpoint Algo BARU Binance (POST /fapi/v1/algoOrder,
    algoType=CONDITIONAL). Signed manual karena ccxt 4.3.89 belum support endpoint ini.
    Raise kalau HTTP != 200."""
    params = {
        "algoType": "CONDITIONAL",
        "symbol": settings.trading_symbol,
        "side": side.upper(),
        "type": order_type,
        "triggerPrice": exchange.price_to_precision(settings.trading_symbol, trigger),
        "workingType": working_type,
    }
    if close_position:
        params["closePosition"] = "true"
    else:
        params["quantity"] = exchange.amount_to_precision(settings.trading_symbol, size)
        params["reduceOnly"] = "true"
    return await _signed_request("POST", "/fapi/v1/algoOrder", params)


async def _cancel_algo_orders() -> None:
    """Batalkan semua conditional algo order untuk simbol (mis. leg TP yg tersisa setelah
    SL kena). Endpoint lama cancel_all_orders TIDAK menyentuh algo order baru."""
    try:
        orders = await _signed_request("GET", "/fapi/v1/openAlgoOrders",
                                       {"symbol": settings.trading_symbol})
    except Exception as e:
        logger.warning("query open algo orders gagal: %s", str(e)[:160])
        return
    for o in orders or []:
        algo_id = o.get("algoId")
        if algo_id is None:
            continue
        try:
            await _signed_request("DELETE", "/fapi/v1/algoOrder", {"algoId": algo_id})
        except Exception as e:
            logger.warning("cancel algo %s gagal: %s", algo_id, str(e)[:160])


async def _place_protective_leg(
    exchange, order_type: str, close_side: str, size: float, trigger: float
) -> bool:
    """Pasang satu leg proteksi (STOP_MARKET / TAKE_PROFIT_MARKET) di Binance.

    Urutan: endpoint Algo BARU dulu (wajib sejak migrasi Binance 2025-12-09), lalu
    fallback ke endpoint lama via ccxt untuk akun yang belum dimigrasi.
    Return True kalau salah satu berhasil.
    """
    # 1) Endpoint Algo baru (signed manual) — closePosition lalu reduceOnly.
    for close_pos in (True, False):
        try:
            await _algo_conditional_order(exchange, order_type, close_side, trigger, size, close_pos)
            return True
        except Exception as e:
            logger.warning("algoOrder %s (%s) gagal: %s",
                           order_type, "closePosition" if close_pos else "reduceOnly", str(e)[:160])

    # 2) Fallback: endpoint lama via ccxt (untuk akun yg belum kena migrasi).
    strategies = [
        {"stopPrice": trigger, "closePosition": True, "workingType": "MARK_PRICE"},
        {"stopPrice": trigger, "reduceOnly": True, "workingType": "MARK_PRICE"},
        {"stopPrice": trigger, "reduceOnly": True},
    ]
    for params in strategies:
        try:
            await exchange.create_order(
                settings.trading_symbol, order_type, close_side, size, None, params
            )
            return True
        except Exception as e:
            logger.warning("native(lama) %s gagal (%s): %s",
                           order_type, "+".join(k for k in params if k != "stopPrice"), str(e)[:160])
    return False


async def _verify_native(exchange) -> int:
    """Hitung conditional order (SL/TP) yang benar-benar aktif. Utama lewat endpoint
    Algo baru (/fapi/v1/openAlgoOrders); fallback ke fetch_open_orders lama."""
    try:
        orders = await _signed_request("GET", "/fapi/v1/openAlgoOrders",
                                       {"symbol": settings.trading_symbol})
        if isinstance(orders, list):
            return sum(
                1 for o in orders
                if "STOP" in (o.get("type") or "").upper()
                or "TAKE_PROFIT" in (o.get("type") or "").upper()
            )
    except Exception as e:
        logger.debug("verifikasi algo open orders gagal: %s", str(e)[:160])

    try:
        orders = await exchange.fetch_open_orders(settings.trading_symbol)
        return sum(
            1 for o in orders
            if "STOP" in (o.get("type") or "").upper()
            or "TAKE_PROFIT" in (o.get("type") or "").upper()
        )
    except Exception:
        return 0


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

    # Algo order baru tidak selalu muncul di fetch_open_orders lama, jadi flag native
    # didasarkan pada keberhasilan penempatan (POST 200). _verify_native cuma info tambahan.
    native_protected = sl_ok and tp_ok
    active = await _verify_native(exchange)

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


def _infer_exit_reason(action: str, exit_price: float, stop_loss: float, take_profit: float) -> str:
    """Infer close reason by comparing exit_price to SL/TP levels.

    Uses a 1.5% tolerance to handle the gap between native fill price and the
    ticker price seen on the next poll (native orders fire at the trigger level
    but the ticker may have moved by the time we detect is_open=False).
    """
    tol = 0.015
    if action == "LONG":
        if exit_price <= stop_loss * (1 + tol):
            return "sl_hit"
        if exit_price >= take_profit * (1 - tol):
            return "tp_hit"
    else:  # SHORT
        if exit_price >= stop_loss * (1 - tol):
            return "sl_hit"
        if exit_price <= take_profit * (1 + tol):
            return "tp_hit"
    return "manual_close"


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


async def _finalize_close(
    exchange, redis, pos: dict, exit_price: float, on_close_callback,
    exit_reason: str = "unknown",
) -> None:
    try:
        await exchange.cancel_all_orders(settings.trading_symbol)
    except Exception:
        pass
    await _cancel_algo_orders()  # bersihkan leg algo yg tersisa (TP/SL pasangannya)
    await _record_closed_trade(pos, exit_price, exit_reason=exit_reason)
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
            if pos.get("paper"):
                await _monitor_paper(redis, pos, on_close_callback)
                await asyncio.sleep(POLL_INTERVAL)
                continue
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
                    reason = _infer_exit_reason(
                        pos["action"], price, pos["stop_loss"], pos["take_profit"]
                    )
                    await _finalize_close(exchange, redis, pos, price, on_close_callback,
                                          exit_reason=reason)
                elif pos.get("native_protected"):
                    # Native SL/TP terdaftar di Binance (pakai MARK_PRICE). Jangan
                    # software-close di harga 'last' supaya tidak ke-trigger wick lebih
                    # awal; cukup tunggu Binance eksekusi lalu bookkeeping (is_open=False).
                    pass
                else:
                    hit = _breached(pos["action"], price, pos["stop_loss"], pos["take_profit"])
                    if hit:
                        sw_reason = "sl_hit" if hit == "STOP_LOSS" else "tp_hit"
                        logger.warning(
                            "Software %s @ %.6f (entry=%.6f SL=%.6f TP=%.6f) — menutup posisi",
                            hit, price, pos["entry"], pos["stop_loss"], pos["take_profit"],
                        )
                        try:
                            await _market_close(exchange, pos["action"], pos["size"])
                        except Exception as e:
                            logger.error("Gagal menutup posisi (software stop): %s", e)
                        else:
                            await _finalize_close(exchange, redis, pos, price, on_close_callback,
                                                  exit_reason=sw_reason)
            except Exception as e:
                logger.warning("monitor_position error: %s", e)
        await asyncio.sleep(POLL_INTERVAL)


async def _monitor_paper(redis, pos: dict, on_close_callback) -> None:
    """Paper position lifecycle: read market price (public), check SL/TP via _breached(),
    and settle virtually through PaperBroker. Never touches a real order endpoint."""
    from backtest.friction import apply_exit_slippage, bps_to_frac
    from execution.paper_broker import PaperBroker
    try:
        exchange = await get_exchange()
        ticker = await exchange.fetch_ticker(settings.trading_symbol)
        price = float(ticker["last"])
    except Exception as e:
        logger.warning("paper monitor price fetch failed: %s", e)
        return

    hit = _breached(pos["action"], price, pos["stop_loss"], pos["take_profit"])
    if not hit:
        return
    paper_reason = "sl_hit" if hit == "STOP_LOSS" else "tp_hit"
    level = pos["stop_loss"] if hit == "STOP_LOSS" else pos["take_profit"]
    slip = bps_to_frac(settings.backtest_slippage_bps) if settings.backtest_enable_slippage else 0.0
    broker = PaperBroker(redis, slip_frac=slip, initial_balance=settings.paper_initial_balance)
    await broker.settle(pos, level)
    exit_price = apply_exit_slippage(level, pos["action"], slip)
    logger.warning("[PAPER] %s @ %.6f (entry=%.6f SL=%.6f TP=%.6f) — closing virtual position",
                   hit, exit_price, pos["entry"], pos["stop_loss"], pos["take_profit"])
    await _record_closed_trade(pos, exit_price, run_mode="paper", exit_reason=paper_reason)
    await redis.delete(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}")
    await on_close_callback(pos, exit_price)


async def _record_closed_trade(
    pos: dict,
    exit_price: float,
    run_mode: str = "live",
    exit_reason: str = "unknown",
) -> None:
    from execution.orderbook import net_pnl_with_funding

    entry, size = pos["entry"], pos["size"]
    gross = (exit_price - entry) * size if pos["action"] == "LONG" else (entry - exit_price) * size

    # Funding attribution (T5): net realised PnL of funding paid over the holding period.
    funding_paid = 0.0
    if run_mode == "live":
        from execution.order_executor import fetch_funding_paid
        try:
            since_ms = int(datetime.fromisoformat(pos["entry_time"]).timestamp() * 1000)
            funding_paid = await fetch_funding_paid(settings.trading_symbol, since_ms)
        except Exception as e:
            logger.warning("funding attribution gagal: %s", e)

    pnl = net_pnl_with_funding(gross, funding_paid)
    pnl_pct = pnl / (entry * size)
    pool = await get_pool()
    async with pool.acquire() as conn:
        trade_id = await conn.fetchval(
            """INSERT INTO trades
               (symbol, direction, entry_price, exit_price, stop_loss, take_profit,
                position_size, pnl_usdt, pnl_pct, entry_time, exit_time, run_mode,
                decision_arm, funding_usdt, exit_reason)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)
               RETURNING id""",
            settings.trading_symbol, pos["action"],
            entry, exit_price, pos["stop_loss"], pos["take_profit"],
            size, pnl, pnl_pct,
            datetime.fromisoformat(pos["entry_time"]),
            datetime.now(timezone.utc), run_mode, settings.decision_arm, funding_paid,
            exit_reason,
        )
        # Link the entry-time component scores to this realised trade (OPP-6). Degrade-safe:
        # a missing/failed attribution row never affects the trade record itself.
        try:
            redis = await get_redis()
            raw = await redis.get(f"attribution:{settings.trading_symbol}")
            if raw:
                a = json.loads(raw)
                await conn.execute(
                    """INSERT INTO signal_attribution
                       (trade_id, symbol, ta_bias, ta_score, sentiment_score, whale_score,
                        onchain_score, fear_greed_value, net_score, llm_confidence,
                        trade_action, decision_arm)
                       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
                    trade_id, settings.trading_symbol, a.get("ta_bias"), a.get("ta_score"),
                    a.get("sentiment_score"), a.get("whale_score"), a.get("onchain_score"),
                    a.get("fear_greed_value"), a.get("net_score"), a.get("llm_confidence"),
                    a.get("trade_action"), a.get("decision_arm"),
                )
                await redis.delete(f"attribution:{settings.trading_symbol}")
        except Exception as e:
            logger.warning("signal_attribution insert gagal: %s", e)
