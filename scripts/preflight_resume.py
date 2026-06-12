"""Read-only preflight checks before resuming the agent after a VM pause."""

import asyncio
import os
import sys


async def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def record(label: str, ok: bool, detail: str = "") -> None:
        results.append((label, ok, detail))
        status = "PASS" if ok else "FAIL"
        suffix = f"  ({detail})" if detail else ""
        print(f"  [{status}] {label}{suffix}")

    print("=== preflight_resume ===\n")

    # --- Env sanity ---
    run_mode = os.environ.get("RUN_MODE", "")
    risk_profile = os.environ.get("RISK_PROFILE", "")
    testnet = os.environ.get("EXCHANGE_TESTNET", "")

    record("RUN_MODE=paper", run_mode == "paper", f"got '{run_mode}'")
    record(
        "RISK_PROFILE=validation",
        risk_profile == "validation",
        f"got '{risk_profile}'",
    )
    record(
        "EXCHANGE_TESTNET=true",
        testnet.lower() in ("true", "1", "yes"),
        f"got '{testnet}'",
    )

    # --- Postgres reachable and trade count >= 12 ---
    try:
        import asyncpg  # type: ignore

        db_url = os.environ.get(
            "DATABASE_URL", "postgresql://trader:trader@localhost:5432/trading"
        )
        conn = await asyncpg.connect(db_url)
        try:
            count: int = await conn.fetchval(
                "SELECT COUNT(*) FROM trades WHERE exit_time IS NOT NULL"
            )
            record("Postgres reachable", True, db_url.split("@")[-1])
            record("trades >= 12", count >= 12, f"found {count}")
        finally:
            await conn.close()
    except Exception as exc:
        record("Postgres reachable", False, str(exc)[:80])
        record("trades >= 12", False, "skipped — DB unreachable")

    # --- Redis: kill switch and open position ---
    try:
        import redis.asyncio as aioredis  # type: ignore

        redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
        r = aioredis.from_url(redis_url, decode_responses=True)
        try:
            kill = await r.get("agent:kill_switch")
            position = await r.get("position:HYPEUSDT")

            record("Redis reachable", True, redis_url.split("@")[-1])
            record(
                "Kill switch SET",
                kill is not None,
                f"value={kill!r}" if kill else "not set — agent will trade on start",
            )
            record(
                "No open position",
                position is None,
                "position exists — confirm closed on exchange"
                if position
                else "confirmed clear",
            )
        finally:
            await r.aclose()
    except Exception as exc:
        record("Redis reachable", False, str(exc)[:80])
        record("Kill switch SET", False, "skipped — Redis unreachable")
        record("No open position", False, "skipped — Redis unreachable")

    # --- Summary ---
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} checks passed.")

    if passed == total:
        print("\nAll checks PASS — safe to start the agent.")
        return 0
    else:
        print("\nFix the FAIL items before starting the agent.")
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
