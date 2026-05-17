import httpx
from config import settings

_BASE = f"https://api.telegram.org/bot{settings.telegram_bot_token}"


async def send(text: str) -> None:
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        return
    async with httpx.AsyncClient(timeout=5) as client:
        await client.post(f"{_BASE}/sendMessage",
                          json={"chat_id": settings.telegram_chat_id, "text": text, "parse_mode": "HTML"})


async def notify_trade_opened(symbol: str, action: str, entry: float, sl: float, tp: float, size: float) -> None:
    await send(f"<b>Trade Opened</b>\n{symbol} {action}\nEntry: {entry:.2f} | SL: {sl:.2f} | TP: {tp:.2f}\nSize: {size:.6f}")


async def notify_trade_closed(symbol: str, exit_price: float, pnl_usdt: float, pnl_pct: float) -> None:
    sign = "+" if pnl_usdt >= 0 else ""
    await send(f"<b>Trade Closed</b>\n{symbol} @ {exit_price:.2f}\nPnL: {sign}{pnl_usdt:.4f} USDT ({sign}{pnl_pct:.2%})")


async def notify_halt(reason: str) -> None:
    await send(f"<b>Agent HALTED</b>\n{reason}")


async def notify_risk_reject(reason: str) -> None:
    await send(f"<b>Risk Reject</b>: {reason}")


async def notify_restart() -> None:
    await send("<b>Agent restarted</b>")


async def notify_backtest_complete(symbol: str, total_return: float, win_rate: float, max_dd: float) -> None:
    await send(f"<b>Backtest Complete</b> — {symbol}\nReturn: {total_return:+.2%} | Win: {win_rate:.1%} | MaxDD: {max_dd:.2%}")
