# Scripts

Run from the repo root, e.g. `docker compose exec live-agent python scripts/check_positions.py`.

**Operations**

| Script | Purpose |
|---|---|
| `check_positions.py` | Balance, positions, SL/TP records and open orders |
| `protect_position.py` | Write a position record to Redis to enable the software stop |
| `close_positions.py` | Market-close all positions and clear Redis records |
| `preflight_resume.py` | Read-only sanity checks before resuming the agent |

**Research (frozen, kept as evidence)**

| Script | Purpose |
|---|---|
| `diagnose_pull_ledger.py`, `diagnose_mae_mfe.py` | Live loss diagnosis (trade ledger, MAE/MFE replay) |
| `funding_feasibility.py` | Funding strategy feasibility study |
| `session_*.py` | Walk-forward backtests and simulations; reports in [docs/research](../docs/research) |

Some research scripts import modules removed in the July 2026 cleanup and need an older commit to re-run.
