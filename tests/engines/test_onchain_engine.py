import pytest

from engines.onchain_engine import (
    taker_flow_imbalance,
    premium_skew,
    classify_cascade,
    onchain_score,
    interpret_onchain,
)
from engines.types import OnChainSignal
from ingestion.hyperliquid import parse_onchain_context


# Hyperliquid recentTrades: side "B" = taker bought (aggressive long flow),
# "A" = taker sold (aggressive short flow). px/sz are strings.
def _trade(side: str, px: str, sz: str) -> dict:
    return {"coin": "HYPE", "side": side, "px": px, "sz": sz, "time": 1, "users": ["0xa", "0xb"]}


def test_taker_flow_imbalance_buy_heavy_is_positive():
    trades = [_trade("B", "60", "10"), _trade("A", "60", "5")]
    out = taker_flow_imbalance(trades)
    assert out["buy_notional"] == pytest.approx(600.0)
    assert out["sell_notional"] == pytest.approx(300.0)
    assert out["imbalance"] == pytest.approx((600 - 300) / 900)


def test_taker_flow_imbalance_empty_is_zero():
    out = taker_flow_imbalance([])
    assert out == {"buy_notional": 0.0, "sell_notional": 0.0, "imbalance": 0.0}


def test_taker_flow_imbalance_ignores_malformed_rows():
    trades = [_trade("B", "60", "10"), {"side": "A", "px": "oops", "sz": "5"}]
    out = taker_flow_imbalance(trades)
    assert out["buy_notional"] == pytest.approx(600.0)
    assert out["sell_notional"] == pytest.approx(0.0)


def test_premium_skew_positive_when_mark_above_oracle():
    assert premium_skew(60.5, 60.0) == pytest.approx(0.5 / 60.0)


def test_premium_skew_zero_oracle_is_zero():
    assert premium_skew(60.5, 0.0) == 0.0


@pytest.mark.parametrize(
    "imbalance,expected",
    [
        (0.7, "SHORT"),   # heavy aggressive buying -> shorts squeezed
        (0.6, "SHORT"),   # boundary inclusive
        (-0.7, "LONG"),   # heavy aggressive selling -> longs cascading out
        (-0.6, "LONG"),
        (0.2, "NONE"),
        (-0.2, "NONE"),
        (0.0, "NONE"),
    ],
)
def test_classify_cascade(imbalance, expected):
    assert classify_cascade(imbalance, threshold=0.6) == expected


def test_onchain_score_maps_cascade_to_d3_contribution():
    # short-side liquidation/squeeze = bullish (+1); long-side cascade = bearish (-1)
    assert onchain_score("SHORT") == 1
    assert onchain_score("LONG") == -1
    assert onchain_score("NONE") == 0


def test_interpret_onchain_buy_spike_is_short_squeeze_bullish():
    trades = [_trade("B", "60", "100"), _trade("B", "60", "50"), _trade("A", "60", "5")]
    sig = interpret_onchain(trades, mark=60.5, oracle=60.0, threshold=0.6)
    assert isinstance(sig, OnChainSignal)
    assert sig.cascade_side == "SHORT"
    assert sig.score == 1
    assert sig.flow_imbalance > 0
    assert sig.trade_count == 3


def test_interpret_onchain_balanced_is_neutral():
    trades = [_trade("B", "60", "10"), _trade("A", "60", "10")]
    sig = interpret_onchain(trades, mark=60.0, oracle=60.0, threshold=0.6)
    assert sig.cascade_side == "NONE"
    assert sig.score == 0


def test_interpret_onchain_no_trades_is_neutral():
    sig = interpret_onchain([], mark=0.0, oracle=0.0)
    assert sig.cascade_side == "NONE"
    assert sig.score == 0
    assert sig.trade_count == 0


# --- ingestion.hyperliquid.parse_onchain_context (pulls mark/oracle/premium) ---

_META = {"universe": [{"name": "BTC"}, {"name": "HYPE"}]}
_CTXS = [
    {"markPx": "65000", "oraclePx": "64990", "premium": "0.0001"},
    {"markPx": "60.50", "oraclePx": "60.00", "premium": "0.0008"},
]


def test_parse_onchain_context_extracts_mark_oracle_premium():
    out = parse_onchain_context(_META, _CTXS, "HYPE")
    assert out["mark_price"] == pytest.approx(60.50)
    assert out["oracle_price"] == pytest.approx(60.00)
    assert out["premium"] == pytest.approx(0.0008)


def test_parse_onchain_context_unknown_coin_degrades_to_zero():
    out = parse_onchain_context(_META, _CTXS, "DOGE")
    assert out == {"mark_price": 0.0, "oracle_price": 0.0, "premium": 0.0}
