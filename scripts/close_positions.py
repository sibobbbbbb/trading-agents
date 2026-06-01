"""
Tutup semua posisi terbuka dengan market order dan hapus record Redis.

Usage:
    docker compose exec live-agent python scripts/close_positions.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from execution.order_executor import close_all_positions


async def main() -> None:
    results = await close_all_positions()
    if not results:
        print("Tidak ada posisi terbuka.")
    else:
        for r in results:
            print(f"✓ Ditutup: {r['side'].upper()} {r['size']} {r['symbol']} — order {r['order_id']}")
    print("Selesai.")


if __name__ == "__main__":
    asyncio.run(main())
