import pytest

from execution.orderbook import (
    depth_notional_within,
    cap_notional_to_depth,
    net_pnl_with_funding,
)


# asks: [price, qty] ascending; bids descending
ASKS = [[100.0, 1.0], [101.0, 2.0], [110.0, 5.0]]
BIDS = [[99.0, 1.0], [98.0, 2.0], [90.0, 5.0]]


def test_depth_notional_buy_within_band():
    # ref=100, dev=3% -> band up to 103; only 100 and 101 levels count
    d = depth_notional_within(ASKS, ref_price=100.0, max_deviation=0.03, side="buy")
    assert d == pytest.approx(100.0 * 1.0 + 101.0 * 2.0)  # 302


def test_depth_notional_sell_within_band():
    # ref=100, dev=3% -> band down to 97; only 99 and 98 levels count
    d = depth_notional_within(BIDS, ref_price=100.0, max_deviation=0.03, side="sell")
    assert d == pytest.approx(99.0 * 1.0 + 98.0 * 2.0)  # 295


def test_cap_shrinks_when_over_fraction():
    # depth 1000, max_fraction 0.1 -> cap 100; intended 250 -> shrink to 100
    allowed, reason = cap_notional_to_depth(250.0, depth_notional=1000.0, max_fraction=0.1)
    assert allowed == pytest.approx(100.0)
    assert reason is None


def test_cap_keeps_when_under_fraction():
    allowed, reason = cap_notional_to_depth(50.0, depth_notional=1000.0, max_fraction=0.1)
    assert allowed == pytest.approx(50.0)
    assert reason is None


def test_cap_rejects_when_no_depth():
    allowed, reason = cap_notional_to_depth(50.0, depth_notional=0.0, max_fraction=0.1)
    assert allowed == 0.0
    assert "insufficient book depth" in reason


def test_net_pnl_subtracts_funding_paid():
    # funding paid (positive cost) reduces realised PnL
    assert net_pnl_with_funding(10.0, funding_paid=2.0) == pytest.approx(8.0)
    # funding received (negative) increases PnL
    assert net_pnl_with_funding(10.0, funding_paid=-3.0) == pytest.approx(13.0)
