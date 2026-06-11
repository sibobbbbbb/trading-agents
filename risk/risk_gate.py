import logging

from agents.state import AccountState, TradeSignal, RiskDecision
from config import RiskProfile, settings

logger = logging.getLogger(__name__)


def validate(
    signal: TradeSignal,
    account: AccountState,
    profile: RiskProfile | None = None,
    mark_price: float | None = None,
) -> RiskDecision:
    """Deterministic, non-bypassable risk gate.

    Reads its constants from a frozen `RiskProfile` (config-driven, never from any
    LLM-derived value). When no profile is passed it uses the configured active
    profile (`validation` by default).
    """
    if profile is None:
        profile = settings.active_risk_profile

    if signal.action == "HOLD":
        return RiskDecision.reject("hold signal — no trade")

    if account.daily_pnl_pct <= -profile.max_daily_drawdown:
        return RiskDecision.halt(f"Daily drawdown limit: {account.daily_pnl_pct:.1%}")

    # Consecutive-loss circuit breaker: halt until a manual /resume clears the streak.
    if account.consecutive_losses >= profile.max_consecutive_losses:
        return RiskDecision.halt(
            f"Loss streak {account.consecutive_losses} >= "
            f"{profile.max_consecutive_losses} — halt until /resume"
        )

    if account.open_positions >= profile.max_open_positions:
        return RiskDecision.reject("position_already_open")

    if signal.stop_loss == 0.0:
        return RiskDecision.reject("stop_loss not defined")

    if signal.entry <= 0:
        return RiskDecision.reject("invalid entry price")

    # Directional sanity: levels must be geometrically consistent with direction.
    # LONG: price is expected to rise → SL must be below entry, TP above entry.
    # SHORT: price is expected to fall → SL must be above entry, TP below entry.
    # Catches stale/inverted levels (evidence: trade 5, TP 62.801 < entry 73.619).
    if signal.action == "LONG":
        if not (signal.stop_loss < signal.entry < signal.take_profit):
            return RiskDecision.reject(
                f"invalid_levels: LONG requires SL < entry < TP "
                f"(SL={signal.stop_loss} entry={signal.entry} TP={signal.take_profit})"
            )
    elif signal.action == "SHORT":
        if not (signal.take_profit < signal.entry < signal.stop_loss):
            return RiskDecision.reject(
                f"invalid_levels: SHORT requires TP < entry < SL "
                f"(TP={signal.take_profit} entry={signal.entry} SL={signal.stop_loss})"
            )

    # Staleness guard: reject if the signal entry price has drifted > 2% from the
    # live mark price. Same threshold as execute_order's MAX_ENTRY_DEVIATION.
    if mark_price is not None and mark_price > 0 and signal.entry > 0:
        stale_pct = abs(signal.entry - mark_price) / mark_price
        if stale_pct > 0.02:
            return RiskDecision.reject(
                f"stale_entry: signal entry {signal.entry:.4f} deviates "
                f"{stale_pct:.1%} from mark {mark_price:.4f} (> 2%)"
            )

    stop_distance = abs(signal.entry - signal.stop_loss)
    if stop_distance == 0:
        return RiskDecision.reject("stop_loss equals entry")

    reward = abs(signal.take_profit - signal.entry)
    rr = reward / stop_distance
    if rr < profile.min_risk_reward:
        return RiskDecision.reject(f"R:R {rr:.2f} below minimum {profile.min_risk_reward}")

    equity = account.total_equity_usdt

    # Loss-oriented sizing: ukuran posisi dipatok supaya kalau SL kena, rugi = max_loss_usd.
    max_loss_usd  = equity * profile.max_loss_per_trade
    position_size = max_loss_usd / stop_distance
    notional      = position_size * signal.entry

    # Auto-safe leverage: likuidasi minimal liq_buffer x jarak SL, di-cap max_leverage.
    # Leverage tinggi -> margin kecil; tapi dijaga supaya SL kena sebelum likuidasi.
    stop_pct      = stop_distance / signal.entry
    safe_leverage = 1.0 / (profile.liq_buffer * stop_pct)
    leverage      = max(1, int(min(safe_leverage, profile.max_leverage)))
    margin        = notional / leverage

    # Balance constraint: clamp notional so margin+fees fit within 90% of available
    # balance. On micro accounts the risk-formula often produces a notional larger than
    # the account can collateralise. Clamping is safe: actual SL-loss <= max_loss_usd.
    _fee_rate = 0.002  # 0.1% open + 0.1% close taker (conservative estimate)
    max_notional_from_balance = (
        account.available_balance_usdt * 0.90 / (1.0 / leverage + _fee_rate)
    )
    if notional > max_notional_from_balance:
        logger.info(
            "Position notional %.2f capped to %.2f (balance constraint)",
            notional, max_notional_from_balance,
        )
        notional = max_notional_from_balance
        position_size = notional / signal.entry
        margin = notional / leverage

    # Min-notional reality check. Under a conservative profile, 1%-of-equity sizing
    # on a small account can fall below the exchange minimum. Do NOT silently inflate
    # risk to clear the minimum — REJECT and surface the real constraint
    # (under-capitalisation for this pair).
    min_notional = account.exchange_min_notional * profile.min_notional_buffer
    if notional < min_notional:
        logger.warning(
            "Position too small for min notional at %.0f%% risk: notional %.2f < min %.2f "
            "(equity %.2f) — capital too small for this pair",
            profile.max_loss_per_trade * 100, notional, min_notional, equity,
        )
        return RiskDecision.reject(
            f"position too small for min notional at {profile.max_loss_per_trade:.0%} risk "
            f"— capital too small for this pair (notional {notional:.2f} < min {min_notional:.2f})"
        )

    return RiskDecision.approve(position_size=position_size, leverage=leverage)
