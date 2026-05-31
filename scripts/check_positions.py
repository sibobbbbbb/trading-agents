"""
Cek posisi terbuka, SL/TP, balance, dan open orders.

Usage:
    docker compose exec live-agent python scripts/check_positions.py
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import settings
from execution.order_executor import get_exchange
from store.redis_client import get_redis


async def main() -> None:
    ex    = await get_exchange()
    redis = await get_redis()

    # ── BALANCE ───────────────────────────────────────────────────────────────
    balance   = await ex.fetch_balance()
    usdt      = balance["USDT"]
    total     = float(usdt.get("total", 0))
    available = float(usdt.get("free",  0))
    used      = float(usdt.get("used",  0))
    print("═" * 42)
    print("  BALANCE")
    print("═" * 42)
    print(f"  Total      : ${total:.4f} USDT")
    print(f"  Available  : ${available:.4f} USDT")
    print(f"  Used margin: ${used:.4f} USDT")

    # ── SL/TP dari Redis (dipasang saat agent buka posisi) ────────────────────
    pos_raw = await redis.get(f"position:{settings.trading_symbol}")
    print()
    print("═" * 42)
    print("  SL / TP  (dari Redis agent)")
    print("═" * 42)
    if pos_raw:
        pos = json.loads(pos_raw)
        entry    = float(pos.get("entry",      0))
        sl       = float(pos.get("stop_loss",  0))
        tp       = float(pos.get("take_profit",0))
        size     = float(pos.get("size",       0))
        action   = pos.get("action", "?")
        notional = size * entry
        sl_pct   = abs(entry - sl) / entry * 100 if entry else 0
        tp_pct   = abs(tp - entry) / entry * 100 if entry else 0
        print(f"  Arah       : {action}")
        print(f"  Entry      : ${entry:.4f}")
        print(f"  Size       : {size}  (≈${notional:.2f})")
        print(f"  Stop Loss  : ${sl:.4f}  (-{sl_pct:.2f}%)")
        print(f"  Take Profit: ${tp:.4f}  (+{tp_pct:.2f}%)")
        print(f"  Dibuka     : {pos.get('entry_time','?')}")
    else:
        print("  (tidak ada posisi tercatat di Redis agent)")

    # ── OPEN POSITIONS (dari exchange) ────────────────────────────────────────
    positions = await ex.fetch_positions([settings.trading_symbol])
    open_pos  = [p for p in positions if abs(float(p.get("contracts", 0) or 0)) > 0]
    print()
    print("═" * 42)
    print(f"  OPEN POSITIONS  ({len(open_pos)} di exchange)")
    print("═" * 42)
    if not open_pos:
        print("  (tidak ada posisi terbuka di exchange)")
    for p in open_pos:
        contracts = float(p.get("contracts", 0) or 0)
        entry_ex  = float(p.get("entryPrice") or 0)
        pnl       = float(p.get("unrealizedPnl") or 0)
        liq       = p.get("liquidationPrice") or "N/A"
        notional  = abs(contracts) * entry_ex
        print(f"  Symbol     : {p.get('symbol')}")
        print(f"  Side       : {p.get('side','').upper()}")
        print(f"  Size       : {contracts}  (≈${notional:.2f})")
        print(f"  Entry      : ${entry_ex:.4f}")
        print(f"  Unreal PnL : ${pnl:+.4f}")
        print(f"  Liq Price  : {liq}")

    # ── OPEN ORDERS (native SL/TP kalau berhasil terpasang) ──────────────────
    orders = await ex.fetch_open_orders(settings.trading_symbol)
    print()
    print("═" * 42)
    print(f"  OPEN ORDERS  ({len(orders)} di exchange)")
    print("═" * 42)
    if not orders:
        print("  (tidak ada open orders — SL/TP dijaga software stop)")
    for o in orders:
        trigger = o.get("triggerPrice") or o.get("stopPrice") or o.get("price") or "-"
        otype   = o.get("type", "?")
        side    = o.get("side", "?").upper()
        amt     = o.get("amount", "?")
        print(f"  {otype:28s} {side:5s}  size={amt}  trigger=${trigger}")

    print()
    await ex.close()


if __name__ == "__main__":
    asyncio.run(main())
