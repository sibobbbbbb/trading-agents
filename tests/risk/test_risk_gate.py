import pytest
from agents.state import AccountState, TradeSignal, RiskDecisionStatus
from risk.risk_gate import validate


def _account(**kw) -> AccountState:
    d = dict(total_equity_usdt=1000.0, available_balance_usdt=900.0,
              daily_pnl_pct=0.0, open_positions=0, exchange_min_notional=5.0)
    return AccountState(**{**d, **kw})


def _signal(**kw) -> TradeSignal:
    d = dict(action="LONG", entry=50000.0, stop_loss=49000.0, take_profit=52100.0, confidence=0.8)
    return TradeSignal(**{**d, **kw})


def test_approve_valid_long():
    d = validate(_signal(), _account())
    assert d.status == RiskDecisionStatus.APPROVE
    # position_size = (1000 * 0.10) / (50000 - 49000) = 0.10
    assert d.position_size == pytest.approx(0.10)
    # stop_pct = 1000/50000 = 2% -> safe_lev = 1/(2*0.02) = 25, capped at MAX_LEVERAGE=10
    assert d.leverage == 10


def test_reject_insufficient_rr():
    d = validate(_signal(take_profit=51500.0), _account())
    assert d.status == RiskDecisionStatus.REJECT
    assert "R:R" in d.reason


def test_reject_missing_stop_loss():
    d = validate(_signal(stop_loss=0.0), _account())
    assert d.status == RiskDecisionStatus.REJECT


def test_reject_position_already_open():
    d = validate(_signal(), _account(open_positions=1))
    assert d.status == RiskDecisionStatus.REJECT
    assert "position_already_open" in d.reason


def test_halt_on_daily_drawdown():
    d = validate(_signal(), _account(daily_pnl_pct=-0.25))
    assert d.status == RiskDecisionStatus.HALT


def test_hold_action_is_rejected():
    d = validate(_signal(action="HOLD"), _account())
    assert d.status == RiskDecisionStatus.REJECT
    assert "hold" in d.reason.lower()


def test_leverage_auto_scales_with_stop_distance():
    # wide 10% stop -> safe_lev = 1/(2*0.10) = 5 (below the 10x cap)
    d = validate(_signal(entry=50000.0, stop_loss=45000.0, take_profit=60000.0), _account())
    assert d.status == RiskDecisionStatus.APPROVE
    assert d.leverage == 5
    # position_size = (1000 * 0.10) / 5000 = 0.02
    assert d.position_size == pytest.approx(0.02)


def test_max_loss_is_fixed_fraction_of_equity():
    # loss-oriented invariant: position_size * stop_distance == equity * 0.10
    sig, acc = _signal(), _account()
    d = validate(sig, acc)
    stop_distance = abs(sig.entry - sig.stop_loss)
    assert d.position_size * stop_distance == pytest.approx(acc.total_equity_usdt * 0.10)


def test_reject_when_margin_exceeds_available():
    # tight 1% stop -> huge notional, leverage capped at 10 -> margin > available
    acc = _account(total_equity_usdt=1000.0, available_balance_usdt=500.0)
    d = validate(_signal(entry=50000.0, stop_loss=49500.0, take_profit=51500.0), acc)
    assert d.status == RiskDecisionStatus.REJECT
    assert "Margin" in d.reason
