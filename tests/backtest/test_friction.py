import pytest

from backtest.friction import (
    apply_entry_slippage,
    apply_exit_slippage,
    funding_payment,
    profit_factor,
    expectancy,
    alpha,
    bps_to_frac,
)


def test_bps_to_frac():
    assert bps_to_frac(15.0) == pytest.approx(0.0015)


def test_entry_slippage_worsens_fill():
    # buying a LONG fills HIGHER than quoted; selling a SHORT fills LOWER
    assert apply_entry_slippage(100.0, "LONG", 0.0015) == pytest.approx(100.15)
    assert apply_entry_slippage(100.0, "SHORT", 0.0015) == pytest.approx(99.85)


def test_exit_slippage_worsens_fill():
    # closing a LONG sells LOWER; closing a SHORT buys HIGHER
    assert apply_exit_slippage(100.0, "LONG", 0.0015) == pytest.approx(99.85)
    assert apply_exit_slippage(100.0, "SHORT", 0.0015) == pytest.approx(100.15)


def test_no_slippage_when_zero():
    assert apply_entry_slippage(100.0, "LONG", 0.0) == 100.0
    assert apply_exit_slippage(100.0, "SHORT", 0.0) == 100.0


def test_funding_long_pays_when_rate_positive():
    # positive funding: longs PAY (cost > 0). notional = size*mark = 1*1000 = 1000
    cost = funding_payment(size=1.0, mark_price=1000.0, funding_rate=0.0001, action="LONG")
    assert cost == pytest.approx(0.1)  # 1000 * 0.0001


def test_funding_short_receives_when_rate_positive():
    cost = funding_payment(size=1.0, mark_price=1000.0, funding_rate=0.0001, action="SHORT")
    assert cost == pytest.approx(-0.1)  # short receives -> negative cost (credit)


def test_profit_factor():
    # gross profit 30, gross loss 10 -> PF 3.0
    assert profit_factor([10.0, 20.0, -10.0]) == pytest.approx(3.0)


def test_profit_factor_no_losses_is_inf():
    assert profit_factor([5.0, 5.0]) == float("inf")


def test_expectancy_is_mean_pnl():
    assert expectancy([10.0, -4.0, 6.0]) == pytest.approx(4.0)
    assert expectancy([]) == 0.0


def test_alpha_is_strategy_minus_buyhold():
    assert alpha(0.12, 0.05) == pytest.approx(0.07)
