# Session A Summary — Safety & Ops Fixes

**Date:** 2026-06-11  
**Branch:** main  
**Commits:** 8fc30c9 → b32c680 (5 commits)  
**Constraint:** No F1–F8 strategy changes. Safety and ops foundations only.

---

## A1 — Remove `micro` risk profile (commit 8fc30c9)

**Diagnosis evidence:** The `micro` profile (15%/trade, 50% daily drawdown) violates every sound position-sizing principle. It existed as a silent fallback that made unknown profile names invisible.

**What changed:**
- `config.py:38–47` — deleted the `"micro"` entry from `RISK_PROFILES`
- `config.py` `active_risk_profile` property — changed from silent `get()` fallback to `ValueError` on unknown profile names
- Only `"validation"` (1%/trade, 3x, 5% dd) and `"aggressive"` (10%/trade, 10x, 20% dd) remain

**Tests added:** `tests/risk/test_risk_gate.py` — 8 tests:
- `test_micro_profile_removed`
- `test_only_valid_profiles_exist`
- `test_unknown_profile_raises_at_startup`
- `test_unknown_profile_typo_raises`
- `test_validation_profile_still_loads`
- `test_aggressive_profile_still_loads`
- `test_validation_profile_documented_values`
- `test_aggressive_profile_documented_values`

---

## A2 — Patch burst-fill race condition (commit 12924c2)

**Diagnosis evidence:** Decision 3923 triggered 4 fills (trades 1–4). The agent re-ran before Redis `position:{symbol}` was written, so `open_positions=0` was seen by concurrent cycles.

**What changed — dual-layer guard:**

Layer A — execution lock (`execution/order_executor.py`):
- Redis `SET NX ex=60` on `lock:execute:{symbol}` at the top of `execute_order()`
- Returns `None` immediately if lock is already held
- `finally` block releases the lock unconditionally

Layer B — placeholder (`main.py` APPROVE path):
- JSON placeholder written to `position:{symbol}` with `ex=120` **before** `execute_order()` is called
- Placeholder deleted in `finally` block if `filled` is `None` or an exception was raised
- Any concurrent cycle polling `open_positions` will see `count=1` and skip

**Tests added:** `tests/execution/test_burst_fill_guard.py` — 5 tests:
- `test_lock_held_returns_none` — second caller blocked by NX lock
- `test_lock_released_on_exception` — lock cleaned up when order raises
- `test_lock_released_on_stale_price` — lock cleaned up on stale-price early return
- `test_placeholder_deleted_when_order_returns_none`
- `test_placeholder_deleted_when_order_raises`

---

## A3 — Close the R:R gate hole (commit e12e121)

**Diagnosis evidence:** Trade 5 — LONG with `entry=73.619`, `TP=62.801`. TP was *below* entry. The gate passed it because it only checked the R:R ratio magnitude, not direction.

**What changed (`risk/risk_gate.py`):**
- Added `mark_price: float | None = None` parameter to `validate()`
- Directional sanity block after `entry <= 0` check:
  - LONG: rejects unless `SL < entry < TP` (reason: `"invalid_levels: LONG requires SL < entry < TP"`)
  - SHORT: rejects unless `TP < entry < SL` (reason: `"invalid_levels: SHORT requires TP < entry < SL"`)
- Staleness guard: if `mark_price` provided and `|entry - mark| / mark > 2%`, rejects with `"stale_entry: ... deviates X% from mark"`

**Tests added:** `tests/risk/test_risk_gate.py` — 11 tests:
- `test_invalid_levels_rejected` (parametrized × 5 cases including the trade-5 scenario)
- `test_valid_long_levels_pass_direction_check`
- `test_valid_short_levels_pass_direction_check`
- `test_stale_entry_rejected_when_mark_price_far`
- `test_stale_entry_accepted_within_threshold`
- `test_no_staleness_check_when_mark_price_none`
- `test_no_staleness_check_when_mark_price_zero`

---

## A4 — Record `exit_reason` on every close (commit 8605e3c)

**Diagnosis evidence:** All 12 trades in the ledger had `exit_reason = NULL`. Post-mortems required manual price inspection to determine whether a trade hit SL, TP, or was manually closed.

**What changed (`execution/sl_tp_manager.py`):**
- Added `_infer_exit_reason(action, exit_price, stop_loss, take_profit) -> str` helper:
  - 1.5% tolerance for polling-to-fill price drift
  - Returns `"sl_hit"`, `"tp_hit"`, or `"manual_close"`
- Added `exit_reason: str = "unknown"` param to `_record_closed_trade()` and `_finalize_close()`
- Updated INSERT SQL to pass `exit_reason` as `$15` (column already existed in schema)
- Native close path calls `_infer_exit_reason()` to infer from ticker price
- Software stop path passes `"sl_hit"` or `"tp_hit"` explicitly
- Paper close path passes the paper-mode reason

**Tests added:** `tests/execution/test_sl_tp_manager.py` — 8 tests:
- `test_infer_sl_hit_long_at_stop`
- `test_infer_sl_hit_long_within_tolerance`
- `test_infer_tp_hit_long`
- `test_infer_tp_hit_long_within_tolerance`
- `test_infer_manual_close_long_midprice`
- `test_infer_sl_hit_short`
- `test_infer_tp_hit_short`
- `test_infer_manual_close_short_midprice`

---

## A5 — Env and config hygiene (commit b32c680)

**Diagnosis evidence:** `.env.example` was missing documentation for `RUN_MODE` and `RISK_PROFILE`. `CRYPTOPANIC_API_KEY` was listed as active but no production code reads it. A default `API_SECRET_KEY=change_me_in_prod` could be accidentally deployed to production.

**What changed:**

`.env.example`:
- Added `RUN_MODE=paper` with explanation referencing Validation Gate
- Added `RISK_PROFILE=validation` with both valid values and explicit note that `"micro"` is removed
- Annotated `CRYPTOPANIC_API_KEY` as vestigial and commented it out

`api/main.py`:
- Added `_INSECURE_KEYS = ("", "dev_secret", "change_me_in_prod")`
- Added `_validate_production_secret(cfg)` — raises `RuntimeError` at startup when `EXCHANGE_TESTNET=false` and key is in `_INSECURE_KEYS`
- Called from `lifespan()` before `create_tables()` so the process hard-exits before any DB or Redis connections are opened

**Tests added:** `tests/api/test_endpoints.py` — 5 tests:
- `test_production_rejects_empty_key`
- `test_production_rejects_dev_secret`
- `test_production_rejects_change_me_in_prod`
- `test_testnet_allows_dev_secret`
- `test_production_allows_strong_key`

---

## What is NOT in this session

F1–F8 strategy changes are deferred to Session B, after:
1. All 5 safety fixes are confirmed green in CI
2. Walk-forward confirmation backtest runs on the patched codebase
3. Results reviewed against the Validation Gate criteria in `LOSS_DIAGNOSIS_AND_FIX_PLAN.md §5`

Do not merge any F-task branches until the walk-forward confirms the A-fixes close the diagnosed loss sources.
