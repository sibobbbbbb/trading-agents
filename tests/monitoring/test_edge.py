import pytest

from monitoring.edge import compute_edge_metrics


def _trade(pnl, entry=100.0, stop_loss=99.0, size=1.0):
    # risk per trade = |entry - stop_loss| * size = 1.0 here
    return {"pnl_usdt": pnl, "entry_price": entry, "stop_loss": stop_loss, "position_size": size}


def test_empty_trades():
    m = compute_edge_metrics([])
    assert m["total_trades"] == 0
    assert m["statistically_meaningful"] is False
    assert m["expectancy_usdt"] == 0.0


def test_basic_metrics():
    trades = [_trade(2.0), _trade(2.0), _trade(-1.0)]  # 2 wins, 1 loss
    m = compute_edge_metrics(trades)
    assert m["total_trades"] == 3
    assert m["win_rate"] == pytest.approx(2 / 3)
    assert m["expectancy_usdt"] == pytest.approx((2 + 2 - 1) / 3)
    assert m["profit_factor"] == pytest.approx(4.0 / 1.0)
    # avg_R: risk=1.0 each -> R = 2,2,-1 -> mean 1.0
    assert m["avg_r"] == pytest.approx(1.0)


def test_sample_size_guard_flips_at_30():
    assert compute_edge_metrics([_trade(1.0)] * 29)["statistically_meaningful"] is False
    assert compute_edge_metrics([_trade(1.0)] * 30)["statistically_meaningful"] is True


def test_avg_r_handles_zero_risk():
    # a trade with entry == stop_loss has undefined R; it must not crash
    m = compute_edge_metrics([{"pnl_usdt": 5.0, "entry_price": 100.0, "stop_loss": 100.0, "position_size": 1.0}])
    assert m["total_trades"] == 1
    assert "avg_r" in m
