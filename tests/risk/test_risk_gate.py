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
    # position_size = (1000 * 0.01) / (50000 - 49000) = 0.01
    assert d.position_size == pytest.approx(0.01)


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
    d = validate(_signal(), _account(daily_pnl_pct=-0.06))
    assert d.status == RiskDecisionStatus.HALT


def test_hold_action_is_rejected():
    d = validate(_signal(action="HOLD"), _account())
    assert d.status == RiskDecisionStatus.REJECT
    assert "hold" in d.reason.lower()
