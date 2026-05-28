from agents.state import AccountState, TradeSignal, RiskDecision
from config import settings

MAX_RISK_PER_TRADE = 0.01
MIN_RISK_REWARD = 2.0
MAX_DAILY_DRAWDOWN = 0.05
MIN_NOTIONAL_BUFFER = 1.05
MAX_OPEN_POSITIONS = 1


def validate(signal: TradeSignal, account: AccountState) -> RiskDecision:
    if signal.action == "HOLD":
        return RiskDecision.reject("hold signal — no trade")

    if account.daily_pnl_pct <= -MAX_DAILY_DRAWDOWN:
        return RiskDecision.halt(f"Daily drawdown limit: {account.daily_pnl_pct:.1%}")

    if account.open_positions >= MAX_OPEN_POSITIONS:
        return RiskDecision.reject("position_already_open")

    if signal.stop_loss == 0.0:
        return RiskDecision.reject("stop_loss not defined")

    stop_distance = abs(signal.entry - signal.stop_loss)
    if stop_distance == 0:
        return RiskDecision.reject("stop_loss equals entry")

    reward = abs(signal.take_profit - signal.entry)
    rr = reward / stop_distance
    if rr < MIN_RISK_REWARD:
        return RiskDecision.reject(f"R:R {rr:.2f} below minimum {MIN_RISK_REWARD}")

    equity = account.total_equity_usdt
    position_size = (equity * MAX_RISK_PER_TRADE) / stop_distance

    # Cap position: di futures, notional bisa sampai balance × leverage
    max_notional = account.available_balance_usdt * settings.futures_leverage * 0.95
    position_size = min(position_size, max_notional / signal.entry)

    notional = position_size * signal.entry
    min_notional = account.exchange_min_notional * MIN_NOTIONAL_BUFFER
    if notional < min_notional:
        return RiskDecision.reject(f"Notional {notional:.2f} below min {min_notional:.2f}")

    fee_estimate = notional * 0.002
    if fee_estimate > equity * 0.10:
        return RiskDecision.reject("Fee exceeds 10% of equity")

    return RiskDecision.approve(position_size=position_size)
