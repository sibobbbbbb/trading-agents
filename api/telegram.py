from datetime import datetime, timezone

import html

import httpx

from config import settings

_BASE = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
_RESTART_COOLDOWN = 300  # seconds — prevent spam on crash loop


async def send(text: str) -> None:
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        return
    if settings.run_mode == "paper":
        text = "🧪 <b>[PAPER]</b>\n" + text  # unmistakable paper-mode marker (T3)
    async with httpx.AsyncClient(timeout=5) as client:
        await client.post(
            f"{_BASE}/sendMessage",
            json={"chat_id": settings.telegram_chat_id, "text": text, "parse_mode": "HTML"},
        )


async def notify_restart() -> None:
    from store.redis_client import get_redis
    redis = await get_redis()
    key = "telegram:last_restart"
    if await redis.exists(key):
        return
    await redis.setex(key, _RESTART_COOLDOWN, "1")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    await send(
        f"🔄 <b>Agent Started</b>\n"
        f"🕐 {now}\n"
        f"📊 Symbol: {settings.trading_symbol}\n"
        f"🌐 Mode: {'TESTNET' if settings.exchange_testnet else 'LIVE'}"
    )


async def notify_trade_opened(symbol: str, action: str, entry: float,
                               sl: float, tp: float, size: float) -> None:
    direction = "🟢 LONG" if action == "LONG" else "🔴 SHORT"
    sl_pct = abs(entry - sl) / entry * 100
    tp_pct = abs(tp - entry) / entry * 100
    rr = tp_pct / sl_pct if sl_pct > 0 else 0
    notional = size * entry
    await send(
        f"📈 <b>Trade Opened — {symbol}</b>\n"
        f"Direction: {direction}\n"
        f"Entry:  <code>{entry:.2f}</code>\n"
        f"SL:     <code>{sl:.2f}</code> (-{sl_pct:.2f}%)\n"
        f"TP:     <code>{tp:.2f}</code> (+{tp_pct:.2f}%)\n"
        f"R:R:    <code>{rr:.1f}x</code>\n"
        f"Size:   <code>{size:.4f}</code> (≈${notional:.2f})"
    )


async def notify_trade_closed(symbol: str, exit_price: float,
                               pnl_usdt: float, pnl_pct: float) -> None:
    emoji = "✅" if pnl_usdt >= 0 else "❌"
    sign = "+" if pnl_usdt >= 0 else ""
    await send(
        f"{emoji} <b>Trade Closed — {symbol}</b>\n"
        f"Exit:  <code>{exit_price:.2f}</code>\n"
        f"PnL:   <code>{sign}{pnl_usdt:.4f} USDT ({sign}{pnl_pct:.2%})</code>"
    )


async def notify_decision(action: str, confidence: float, reasoning: str,
                           risk_status: str, risk_reason: str) -> None:
    if action == "HOLD" and risk_status != "APPROVE":
        return  # silent on routine HOLDs
    emoji = {"LONG": "🟢", "SHORT": "🔴", "HOLD": "⏸️"}.get(action, "❓")
    status_emoji = "✅" if risk_status == "APPROVE" else "🚫"
    await send(
        f"{emoji} <b>Agent Decision — {action}</b>\n"
        f"Confidence: <code>{confidence:.0%}</code>\n"
        f"Risk: {status_emoji} {html.escape(risk_reason[:80])}\n"
        f"Reasoning: {html.escape(reasoning[:120])}"
    )


async def notify_halt(reason: str) -> None:
    await send(f"🛑 <b>Agent HALTED</b>\n{html.escape(reason)}")


async def notify_risk_reject(reason: str) -> None:
    pass  # silent — too noisy to send every reject


async def notify_error(context: str, error: str) -> None:
    await send(f"⚠️ <b>Error — {html.escape(context)}</b>\n<code>{html.escape(error[:200])}</code>")


async def notify_backtest_complete(symbol: str, total_return: float,
                                    win_rate: float, max_dd: float) -> None:
    emoji = "📈" if total_return >= 0 else "📉"
    await send(
        f"{emoji} <b>Backtest Complete — {symbol}</b>\n"
        f"Return:  <code>{total_return:+.2%}</code>\n"
        f"Win Rate: <code>{win_rate:.1%}</code>\n"
        f"Max DD:  <code>{max_dd:.2%}</code>"
    )
