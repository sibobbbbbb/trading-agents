from agents.state import AccountState, TradeSignal, RiskDecision

MAX_LOSS_PER_TRADE = 0.10   # max rugi 10% equity per trade ($1 di $10)
MIN_RISK_REWARD = 2.0
MAX_DAILY_DRAWDOWN = 0.20   # halt kalau rugi >20% sehari (~2 trade rugi @10%)
MIN_NOTIONAL_BUFFER = 1.05
MAX_OPEN_POSITIONS = 1
LIQ_BUFFER = 2.0            # likuidasi minimal 2x jarak SL dari entry
MAX_LEVERAGE = 10           # plafon leverage


def validate(signal: TradeSignal, account: AccountState) -> RiskDecision:
    if signal.action == "HOLD":
        return RiskDecision.reject("hold signal — no trade")

    if account.daily_pnl_pct <= -MAX_DAILY_DRAWDOWN:
        return RiskDecision.halt(f"Daily drawdown limit: {account.daily_pnl_pct:.1%}")

    if account.open_positions >= MAX_OPEN_POSITIONS:
        return RiskDecision.reject("position_already_open")

    if signal.stop_loss == 0.0:
        return RiskDecision.reject("stop_loss not defined")

    if signal.entry <= 0:
        return RiskDecision.reject("invalid entry price")

    stop_distance = abs(signal.entry - signal.stop_loss)
    if stop_distance == 0:
        return RiskDecision.reject("stop_loss equals entry")

    reward = abs(signal.take_profit - signal.entry)
    rr = reward / stop_distance
    if rr < MIN_RISK_REWARD:
        return RiskDecision.reject(f"R:R {rr:.2f} below minimum {MIN_RISK_REWARD}")

    equity = account.total_equity_usdt

    # Loss-oriented sizing: ukuran posisi dipatok supaya kalau SL kena, rugi = max_loss_usd.
    max_loss_usd  = equity * MAX_LOSS_PER_TRADE
    position_size = max_loss_usd / stop_distance
    notional      = position_size * signal.entry

    # Auto-safe leverage: likuidasi minimal LIQ_BUFFER x jarak SL, di-cap MAX_LEVERAGE.
    # Leverage tinggi -> margin kecil; tapi dijaga supaya SL kena sebelum likuidasi.
    stop_pct      = stop_distance / signal.entry
    safe_leverage = 1.0 / (LIQ_BUFFER * stop_pct)
    leverage      = max(1, int(min(safe_leverage, MAX_LEVERAGE)))
    margin        = notional / leverage

    min_notional = account.exchange_min_notional * MIN_NOTIONAL_BUFFER
    if notional < min_notional:
        return RiskDecision.reject(f"Notional {notional:.2f} below min {min_notional:.2f}")

    # Gabungkan margin + fee taker (0.04% open + 0.04% close), pakai 90% buffer
    # supaya ada ruang untuk maintenance margin dan rounding Binance.
    fee_estimate = notional * 0.002
    required = margin + fee_estimate
    if required > account.available_balance_usdt * 0.90:
        return RiskDecision.reject(
            f"Margin+fee {required:.2f} exceeds 90% of available {account.available_balance_usdt:.2f}"
        )

    return RiskDecision.approve(position_size=position_size, leverage=leverage)
