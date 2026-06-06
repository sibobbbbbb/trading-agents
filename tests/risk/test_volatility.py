import math

import pytest

from risk.volatility import (
    log_returns,
    realized_volatility,
    parametric_var,
    historical_var,
    vol_target_fraction,
)


def test_log_returns_basic():
    r = log_returns([100.0, 110.0, 121.0])
    assert len(r) == 2
    assert r[0] == pytest.approx(math.log(1.1))
    assert r[1] == pytest.approx(math.log(1.1))


def test_log_returns_too_short_is_empty():
    assert log_returns([100.0]) == []
    assert log_returns([]) == []


def test_realized_volatility_constant_series_is_zero():
    # No price change -> zero volatility.
    assert realized_volatility([100.0] * 50) == pytest.approx(0.0)


def test_realized_volatility_annualizes_with_period_count():
    # Alternating +/-1% closes: per-step std is known; annualization scales by sqrt(N).
    closes = [100.0, 101.0, 100.0, 101.0, 100.0, 101.0, 100.0, 101.0]
    vol_hourly = realized_volatility(closes, periods_per_year=1)   # un-annualized std
    vol_annual = realized_volatility(closes, periods_per_year=24)
    assert vol_hourly > 0
    assert vol_annual == pytest.approx(vol_hourly * math.sqrt(24), rel=1e-6)


def test_parametric_var_positive_for_volatile_series():
    # Symmetric returns -> 95% parametric VaR is roughly 1.645 * std.
    returns = [-0.02, 0.02, -0.02, 0.02, -0.02, 0.02]
    var95 = parametric_var(returns, confidence=0.95)
    assert var95 > 0
    # higher confidence -> larger loss estimate
    assert parametric_var(returns, confidence=0.99) > var95


def test_parametric_var_empty_is_zero():
    assert parametric_var([], confidence=0.95) == 0.0


def test_historical_var_picks_tail_loss():
    # worst loss is 0.10; at 95% over 20 points the tail index lands on a large loss
    returns = [0.01] * 19 + [-0.10]
    hv = historical_var(returns, confidence=0.95)
    assert hv == pytest.approx(0.10)


def test_historical_var_empty_is_zero():
    assert historical_var([], confidence=0.95) == 0.0


def test_vol_target_fraction_scales_down_when_vol_high():
    # realized 80% vs target 40% -> halve exposure
    assert vol_target_fraction(0.80, 0.40) == pytest.approx(0.5)


def test_vol_target_fraction_caps_at_max_when_vol_low():
    # realized below target would imply >1x; capped at max_fraction
    assert vol_target_fraction(0.20, 0.40, max_fraction=1.0) == pytest.approx(1.0)


def test_vol_target_fraction_zero_vol_returns_max():
    assert vol_target_fraction(0.0, 0.40, max_fraction=1.0) == pytest.approx(1.0)
