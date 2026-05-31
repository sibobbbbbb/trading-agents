"""
Tulis record posisi ke Redis agar software stop aktif melindungi posisi yang
sudah terbuka tapi tidak tercatat (mis. setelah agent restart).

Usage:
    docker compose exec live-agent python scripts/protect_position.py \
        --action LONG \
        --entry 66.609 \
        --size 0.44 \
        --sl 63.28 \
        --tp 74.02

Argumen:
    --action  LONG atau SHORT
    --entry   Harga entry posisi
    --size    Ukuran posisi (contracts)
    --sl      Stop Loss price
    --tp      Take Profit price
"""
import asyncio
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import settings
from store.redis_client import get_redis


async def main(action: str, entry: float, size: float, sl: float, tp: float) -> None:
    redis  = await get_redis()
    key    = f"position:{settings.trading_symbol}"

    sl_pct = abs(entry - sl) / entry * 100
    tp_pct = abs(tp - entry) / entry * 100
    rr     = tp_pct / sl_pct if sl_pct else 0

    print(f"Symbol   : {settings.trading_symbol}")
    print(f"Action   : {action.upper()}")
    print(f"Entry    : ${entry:.4f}")
    print(f"Size     : {size}  (≈${size * entry:.2f})")
    print(f"SL       : ${sl:.4f}  (-{sl_pct:.2f}%)")
    print(f"TP       : ${tp:.4f}  (+{tp_pct:.2f}%)")
    print(f"R:R      : {rr:.2f}x")
    print()

    pos_data = json.dumps({
        "symbol":      settings.trading_symbol,
        "action":      action.upper(),
        "entry":       entry,
        "stop_loss":   sl,
        "take_profit": tp,
        "size":        size,
        "entry_time":  datetime.now(timezone.utc).isoformat(),
    })

    await redis.set(key, pos_data)
    print(f"✓ Redis key '{key}' berhasil ditulis.")
    print("  Software stop sekarang aktif — monitor_position akan menjaga posisi ini.")
    print("  Verifikasi: docker compose exec live-agent python scripts/check_positions.py")


def _parse() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Protect an open position via Redis software stop")
    p.add_argument("--action", required=True, choices=["LONG", "SHORT", "long", "short"])
    p.add_argument("--entry",  required=True, type=float)
    p.add_argument("--size",   required=True, type=float)
    p.add_argument("--sl",     required=True, type=float, help="Stop Loss price")
    p.add_argument("--tp",     required=True, type=float, help="Take Profit price")
    return p.parse_args()


if __name__ == "__main__":
    args = _parse()
    asyncio.run(main(args.action, args.entry, args.size, args.sl, args.tp))
