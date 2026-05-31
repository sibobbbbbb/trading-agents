# Loss-Oriented Position Sizing + Auto-Safe Leverage

**Date:** 2026-05-31
**Status:** Approved

## Problem

On a $10 micro account the previous sizing (`equity × risk% / stop_distance`,
capped by `available × futures_leverage × 0.95`) coupled position size to a
static 3x leverage and a 2% risk fraction. The user wants each trade to risk a
fixed dollar amount (max loss), keep the locked margin small via leverage, and
never get liquidated before the stop loss triggers.

## Decisions (from brainstorming)

- **Max loss per trade:** 10% of equity ($1 on $10). This drives position size.
- **Leverage:** auto-computed per trade — highest leverage that keeps the
  liquidation price at least `LIQ_BUFFER × stop_distance` beyond entry, capped at
  `MAX_LEVERAGE`.
- **Liquidation buffer:** `LIQ_BUFFER = 2.0` (liquidation ≥ 2× the SL distance).
- **Max leverage ceiling:** 10x.
- **Daily drawdown halt:** raised 5% → 20% to stay consistent with a 10% per-trade
  loss (allows ~2 losing trades before halting).

## Algorithm (`risk/risk_gate.py::validate`)

```
max_loss_usd  = equity × MAX_LOSS_PER_TRADE          # 0.10 → $1
stop_distance = |entry − stop_loss|
position_size = max_loss_usd / stop_distance         # locks max loss at $1
notional      = position_size × entry
stop_pct      = stop_distance / entry
leverage      = floor( min( 1 / (LIQ_BUFFER × stop_pct), MAX_LEVERAGE ) )   # >= 1
margin        = notional / leverage

REJECT if:
  - RR (reward/stop_distance) < MIN_RISK_REWARD (2.0)
  - notional < exchange_min_notional × MIN_NOTIONAL_BUFFER (1.05)
  - margin   > available_balance × 0.95
APPROVE(position_size, leverage) otherwise
```

Key identity: when leverage is not capped, `margin = LIQ_BUFFER × max_loss_usd`
(≈ $2), independent of stop distance. Capped (tight stops) → smaller leverage
slot, slightly higher margin, liquidation even farther from SL (safer).

## Constants

| Constant | Value | Note |
|---|---|---|
| `MAX_LOSS_PER_TRADE` | 0.10 | replaces `MAX_RISK_PER_TRADE` |
| `MAX_DAILY_DRAWDOWN` | 0.20 | was 0.05 |
| `LIQ_BUFFER` | 2.0 | liquidation >= 2x SL distance |
| `MAX_LEVERAGE` | 10 | hard ceiling |
| `MIN_RISK_REWARD` | 2.0 | unchanged |
| `MIN_NOTIONAL_BUFFER` | 1.05 | unchanged |

## Worked examples (equity $10, entry $45)

| Scenario | SL | size | notional | leverage | margin | liq | max loss |
|---|---|---|---|---|---|---|---|
| Normal (-5%) | 42.75 | 0.444 | $20 | 10x | $2.0 | ~-10% | $1 |
| Tight (-3%) | 43.65 | 0.74 | $33 | 10x (cap) | $3.3 | ~-10% | $1 |
| Wide (-10%) | 40.50 | 0.222 | $10 | 5x | $2.0 | ~-20% | $1 |

## File changes

1. `risk/risk_gate.py` — new constants + algorithm; remove old leverage-cap line.
2. `agents/state.py` — `RiskDecision` gains `leverage: int = 1`.
3. `execution/order_executor.py` — `execute_order(signal, position_size, leverage)`
   calls `set_leverage(leverage)` before the market order.
4. `main.py` — pass `risk_decision.leverage` to `execute_order`.
5. `tests/risk/test_risk_gate.py` — update expectations (0.10 sizing + leverage field).

## Out of scope / noted

- `AccountState.daily_pnl_pct` is currently hardcoded `0.0` in
  `fetch_account_state`, so the daily-drawdown halt is inert until real daily PnL
  tracking is wired. Tracked separately.
