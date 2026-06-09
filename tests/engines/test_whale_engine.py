import pytest

from engines.whale_engine import (
    filter_large_trades,
    whale_flow,
    whale_score,
    interpret_whale,
)
from engines.types import WhaleSignal


def _trade(side: str, px: str, sz: str) -> dict:
    return {"coin": "HYPE", "side": side, "px": px, "sz": sz, "time": 1, "users": ["0xwhale", "0xmm"]}


def test_filter_large_trades_keeps_only_above_threshold():
    trades = [
        _trade("B", "60", "1000"),   # 60_000 notional -> whale
        _trade("A", "60", "10"),     # 600 notional -> retail
        _trade("B", "60", "900"),    # 54_000 notional -> whale
    ]
    large = filter_large_trades(trades, min_notional=50_000)
    assert len(large) == 2


def test_filter_large_trades_skips_malformed():
    trades = [_trade("B", "60", "1000"), {"side": "B", "px": "x", "sz": "1000"}]
    assert len(filter_large_trades(trades, min_notional=50_000)) == 1


def test_whale_flow_net_long_when_buys_dominate():
    large = [_trade("B", "60", "1000"), _trade("B", "60", "1000"), _trade("A", "60", "1000")]
    out = whale_flow(large)
    assert out["long_notional"] == pytest.approx(120_000.0)
    assert out["short_notional"] == pytest.approx(60_000.0)
    assert out["long_pct"] == pytest.approx(2 / 3)
    assert out["net_flow_usd"] == pytest.approx(60_000.0)


def test_whale_flow_empty_is_balanced_neutral():
    out = whale_flow([])
    assert out["long_pct"] == pytest.approx(0.5)
    assert out["net_flow_usd"] == 0.0


@pytest.mark.parametrize(
    "long_pct,expected",
    [
        (0.90, 2),   # net long >65%
        (0.66, 2),
        (0.65, 1),   # net long 55-65%
        (0.55, 1),
        (0.50, 0),   # mixed
        (0.46, 0),
        (0.45, -1),  # net short 55-65% (short_pct 0.55-0.65)
        (0.35, -1),
        (0.34, -2),  # net short >65%
        (0.10, -2),
    ],
)
def test_whale_score_bands(long_pct, expected):
    assert whale_score(long_pct) == expected


def test_interpret_whale_strong_buy_is_smart_money_long():
    trades = [_trade("B", "60", "2000"), _trade("B", "60", "2000"), _trade("A", "60", "10")]
    sig = interpret_whale(trades, min_notional=50_000)
    assert isinstance(sig, WhaleSignal)
    assert sig.score == 2
    assert sig.long_pct > 0.65
    assert sig.net_flow_usd > 0
    assert sig.whale_count == 2          # the 600-notional sell is filtered out
    assert sig.conviction == pytest.approx(1.0)


def test_interpret_whale_no_large_trades_is_neutral():
    trades = [_trade("B", "60", "10"), _trade("A", "60", "10")]   # all retail-sized
    sig = interpret_whale(trades, min_notional=50_000)
    assert sig.score == 0
    assert sig.whale_count == 0
    assert sig.conviction == 0.0
    assert sig.long_pct == pytest.approx(0.5)
