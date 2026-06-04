"""
Telegram command bot — long-polling loop.
Handles /commands from the authorized chat_id only.
Runs as an asyncio task alongside the agent loop.
"""
import asyncio
import html
import json
import logging

import httpx

from config import settings
from store.redis_client import get_redis

logger = logging.getLogger(__name__)

_BASE = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
_OFFSET_KEY = "telegram:bot_offset"
_AWAIT_CHECK_TTL = 120  # detik — berapa lama bot nunggu simbol setelah /check

_HELP_TEXT = (
    "🤖 <b>Perintah Bot Trading</b>\n\n"
    "/status — Status agent + balance\n"
    "/positions — Detail posisi terbuka\n"
    "/check — Cek TA + sentiment koin (mis. <code>/check BTCUSDT.P</code>)\n"
    "/halt — Hentikan trading (kill switch ON)\n"
    "/resume — Lanjutkan trading (kill switch OFF)\n"
    "/close confirm — Tutup semua posisi (market order)\n"
    "/help — Tampilkan perintah ini"
)


async def _api(client: httpx.AsyncClient, method: str, **kwargs) -> dict:
    r = await client.post(f"{_BASE}/{method}", json=kwargs)
    return r.json()


async def _reply(client: httpx.AsyncClient, chat_id: int, text: str) -> None:
    await _api(client, "sendMessage",
               chat_id=chat_id, text=text, parse_mode="HTML")


# ── Command handlers ──────────────────────────────────────────────────────────

async def _cmd_status(client: httpx.AsyncClient, chat_id: int) -> None:
    from execution.order_executor import get_exchange
    redis = await get_redis()
    halted = bool(await redis.exists("agent:kill_switch"))
    pos_raw = await redis.get(f"position:{settings.trading_symbol}")

    try:
        ex = await get_exchange()
        balance = await ex.fetch_balance()
        usdt = balance["USDT"]
        total = float(usdt.get("total", 0))
        available = float(usdt.get("free", 0))
        bal_line = f"💰 Total: <code>${total:.4f}</code> | Free: <code>${available:.4f}</code>"
    except Exception as e:
        bal_line = f"⚠️ Balance error: {html.escape(str(e)[:100])}"

    status_str = "🛑 HALTED" if halted else "✅ RUNNING"
    pos_str = "Ada posisi terbuka" if pos_raw else "Tidak ada posisi"

    await _reply(client, chat_id,
                 f"🤖 <b>Agent Status</b>\n"
                 f"Status : {status_str}\n"
                 f"Symbol : {settings.trading_symbol}\n"
                 f"{bal_line}\n"
                 f"Posisi : {pos_str}")


async def _cmd_positions(client: httpx.AsyncClient, chat_id: int) -> None:
    from execution.order_executor import get_exchange
    redis = await get_redis()
    lines = [f"📊 <b>Posisi — {settings.trading_symbol}</b>"]

    pos_raw = await redis.get(f"position:{settings.trading_symbol}")
    if pos_raw:
        pos = json.loads(pos_raw)
        entry = float(pos.get("entry", 0))
        sl = float(pos.get("stop_loss", 0))
        tp = float(pos.get("take_profit", 0))
        size = float(pos.get("size", 0))
        sl_pct = abs(entry - sl) / entry * 100 if entry else 0
        tp_pct = abs(tp - entry) / entry * 100 if entry else 0
        prot = ("🛡️ NATIVE (terdaftar di Binance)" if pos.get("native_protected")
                else "⚙️ SOFTWARE stop (butuh agent hidup)")
        lines.append(
            f"\n<b>Agent record:</b>\n"
            f"  Arah  : {pos.get('action')}  |  Size: {size} (≈${size * entry:.2f})\n"
            f"  Entry : <code>${entry:.4f}</code>\n"
            f"  SL    : <code>${sl:.4f}</code> (-{sl_pct:.2f}%)\n"
            f"  TP    : <code>${tp:.4f}</code> (+{tp_pct:.2f}%)\n"
            f"  Proteksi: {prot}\n"
            f"  Waktu : {pos.get('entry_time', '?')}"
        )
    else:
        lines.append("\nAgent: tidak ada record posisi di Redis")

    try:
        ex = await get_exchange()
        positions = await ex.fetch_positions([settings.trading_symbol])
        open_pos = [p for p in positions if abs(float(p.get("contracts", 0) or 0)) > 0]
        if open_pos:
            for p in open_pos:
                contracts = float(p.get("contracts", 0) or 0)
                entry_ex = float(p.get("entryPrice") or 0)
                pnl = float(p.get("unrealizedPnl") or 0)
                liq = p.get("liquidationPrice") or "N/A"
                sign = "+" if pnl >= 0 else ""
                lines.append(
                    f"\n<b>Exchange:</b>\n"
                    f"  {p.get('side', '').upper()}  {abs(contracts)} @ <code>${entry_ex:.4f}</code>\n"
                    f"  PnL : <code>{sign}${pnl:.4f}</code>  |  Liq: <code>{liq}</code>"
                )
        else:
            lines.append("\nExchange: tidak ada posisi terbuka")
    except Exception as e:
        lines.append(f"\nExchange error: {html.escape(str(e)[:100])}")

    await _reply(client, chat_id, "\n".join(lines))


async def _cmd_halt(client: httpx.AsyncClient, chat_id: int) -> None:
    redis = await get_redis()
    await redis.set("agent:kill_switch", "1")
    await _reply(client, chat_id,
                 "🛑 <b>Kill switch ON</b>\nAgent tidak akan membuka order baru.")


async def _cmd_resume(client: httpx.AsyncClient, chat_id: int) -> None:
    redis = await get_redis()
    await redis.delete("agent:kill_switch")
    await redis.delete("agent:loss_streak")  # reset consecutive-loss breaker
    await _reply(client, chat_id,
                 "✅ <b>Kill switch OFF</b>\nAgent kembali aktif (loss streak direset).")


async def _cmd_close(client: httpx.AsyncClient, chat_id: int) -> None:
    from execution.order_executor import close_all_positions
    await _reply(client, chat_id, "⏳ Menutup semua posisi...")
    try:
        results = await close_all_positions()
        if not results:
            await _reply(client, chat_id, "ℹ️ Tidak ada posisi terbuka untuk ditutup.")
        else:
            lines = ["✅ <b>Posisi ditutup:</b>"]
            for r in results:
                lines.append(
                    f"  {r['side'].upper()} {r['size']} {r['symbol']}"
                    f" → order <code>{r['order_id']}</code>"
                )
            await _reply(client, chat_id, "\n".join(lines))
    except Exception as e:
        await _reply(client, chat_id,
                     f"❌ Error saat menutup posisi:\n<code>{html.escape(str(e)[:300])}</code>")


async def _cmd_check(client: httpx.AsyncClient, chat_id: int, symbol: str) -> None:
    """On-demand TA + sentiment untuk satu simbol. Terisolasi dari live trading."""
    from engines.on_demand import analyze_symbol
    from engines.types import Bias

    await _reply(client, chat_id, f"🔍 Menganalisa <b>{html.escape(symbol)}</b>...")
    try:
        r = await analyze_symbol(symbol)
    except ValueError as e:
        await _reply(client, chat_id, f"⚠️ {html.escape(str(e))}")
        return
    except Exception as e:
        await _reply(client, chat_id,
                     f"❌ Gagal analisa:\n<code>{html.escape(str(e)[:300])}</code>")
        return

    ta = r.ta
    bias_emoji = {Bias.BULLISH: "🟢", Bias.BEARISH: "🔴", Bias.NEUTRAL: "⚪"}.get(ta.bias, "⚪")
    if r.sentiment_score > 0.2:
        s_emoji = "🟢"
    elif r.sentiment_score < -0.2:
        s_emoji = "🔴"
    else:
        s_emoji = "⚪"

    trend = "di atas" if r.price > ta.ema200 else "di bawah"
    await _reply(client, chat_id,
                 f"📊 <b>{r.symbol}</b>  —  <code>${r.price:.4f}</code>\n"
                 f"\n<b>Struktur Chart (1h):</b>\n"
                 f"  Bias   : {bias_emoji} {ta.bias.value}\n"
                 f"  Trend  : harga {trend} EMA200 (<code>${ta.ema200:.4f}</code>)\n"
                 f"  EMA9/21: <code>${ta.ema9:.4f}</code> / <code>${ta.ema21:.4f}</code>\n"
                 f"  RSI    : <code>{ta.rsi:.1f}</code>  |  ADX: <code>{ta.adx:.1f}</code>\n"
                 f"  MACD   : <code>{ta.macd_hist:+.4f}</code> (hist)\n"
                 f"  Support: <code>${ta.support:.4f}</code>\n"
                 f"  Resist : <code>${ta.resistance:.4f}</code>\n"
                 f"  Vol    : <code>{ta.volume_ratio:.2f}x</code> rata-rata\n"
                 f"\n<b>Sentiment:</b>\n"
                 f"  Skor   : {s_emoji} <code>{r.sentiment_score:+.2f}</code>\n"
                 f"  {html.escape(r.sentiment_summary[:160])}\n"
                 f"\n<i>ℹ️ Hanya analisa — tidak memengaruhi trading.</i>")


# ── Update dispatcher ─────────────────────────────────────────────────────────

async def _handle(client: httpx.AsyncClient, message: dict) -> None:
    chat_id = message.get("chat", {}).get("id")
    text = (message.get("text") or "").strip()

    if str(chat_id) != str(settings.telegram_chat_id):
        return  # abaikan chat yang tidak diotorisasi

    redis = await get_redis()
    await_key = f"telegram:await_check:{chat_id}"

    if not text.startswith("/"):
        # Pesan biasa: kalau habis /check tanpa simbol, perlakukan teks ini sbg simbol.
        if text and await redis.exists(await_key):
            await redis.delete(await_key)
            await _cmd_check(client, chat_id, text.split()[0])
        return

    # Strip @botname suffix dan normalize
    cmd = text.split()[0].lower().lstrip("/").split("@")[0]

    if cmd == "help":
        await _reply(client, chat_id, _HELP_TEXT)
    elif cmd == "status":
        await _cmd_status(client, chat_id)
    elif cmd == "positions":
        await _cmd_positions(client, chat_id)
    elif cmd == "check":
        parts = text.split()
        if len(parts) >= 2:
            await _cmd_check(client, chat_id, parts[1])
        else:
            await redis.setex(await_key, _AWAIT_CHECK_TTL, "1")
            await _reply(client, chat_id,
                         "🔍 Kirim simbol yang mau dicek (mis. <code>BTCUSDT.P</code> atau <code>ETHUSDT</code>).")
    elif cmd == "halt":
        await _cmd_halt(client, chat_id)
    elif cmd == "resume":
        await _cmd_resume(client, chat_id)
    elif cmd == "close":
        parts = text.split()
        if len(parts) >= 2 and parts[1].lower() == "confirm":
            await _cmd_close(client, chat_id)
        else:
            await _reply(client, chat_id,
                         "⚠️ Ketik <code>/close confirm</code> untuk tutup semua posisi.")
    else:
        await _reply(client, chat_id,
                     f"Perintah tidak dikenal: <code>{html.escape(cmd)}</code>\n\n{_HELP_TEXT}")


# ── Main polling loop ─────────────────────────────────────────────────────────

async def run_bot() -> None:
    """Long-polling loop. Berjalan selamanya, toleran terhadap error jaringan."""
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        logger.info("Telegram bot: token/chat_id tidak dikonfigurasi — polling dilewati")
        return

    redis = await get_redis()

    # Timeout: connect 5s, read 40s (cukup untuk long-poll 30s Telegram)
    timeout = httpx.Timeout(connect=5.0, read=40.0, write=5.0, pool=5.0)

    async with httpx.AsyncClient(timeout=timeout) as client:
        offset_raw = await redis.get(_OFFSET_KEY)
        offset = int(offset_raw) if offset_raw else 0
        logger.info("Telegram bot started (offset=%d)", offset)

        while True:
            try:
                data = await _api(
                    client, "getUpdates",
                    offset=offset, timeout=30,
                    allowed_updates=["message"],
                )
                if not data.get("ok"):
                    await asyncio.sleep(5)
                    continue

                for update in data.get("result", []):
                    update_id = update["update_id"]
                    offset = update_id + 1
                    await redis.set(_OFFSET_KEY, str(offset))
                    if "message" in update:
                        try:
                            await _handle(client, update["message"])
                        except Exception as e:
                            logger.warning("Bot handle error: %s", e)

            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("Bot polling error: %s", e)
                await asyncio.sleep(5)
