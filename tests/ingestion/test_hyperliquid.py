import pytest

from ingestion.hyperliquid import (
    parse_asset_context,
    funding_spread,
    coin_from_symbol,
)


# Synthetic metaAndAssetCtxs response shaped like the real HyperLiquid /info payload.
META = {
    "universe": [
        {"name": "BTC", "szDecimals": 5},
        {"name": "HYPE", "szDecimals": 2},
        {"name": "ETH", "szDecimals": 4},
    ]
}
CTXS = [
    {"funding": "0.0000100", "openInterest": "500.0", "markPx": "65000.0"},
    {"funding": "0.0000250", "openInterest": "1200.5", "markPx": "60.50"},
    {"funding": "-0.0000050", "openInterest": "9000.0", "markPx": "3000.0"},
]


def test_coin_from_symbol_strips_quote():
    assert coin_from_symbol("HYPEUSDT") == "HYPE"
    assert coin_from_symbol("BTCUSDT") == "BTC"
    assert coin_from_symbol("ETHBUSD") == "ETH"


def test_parse_asset_context_matches_coin_by_index():
    ctx = parse_asset_context(META, CTXS, "HYPE")
    assert ctx["funding_rate"] == pytest.approx(0.0000250)
    assert ctx["open_interest"] == pytest.approx(1200.5)
    assert ctx["mark_price"] == pytest.approx(60.50)


def test_parse_asset_context_unknown_coin_degrades_to_zero():
    ctx = parse_asset_context(META, CTXS, "DOGE")
    assert ctx == {"funding_rate": 0.0, "open_interest": 0.0, "mark_price": 0.0}


def test_parse_asset_context_handles_missing_fields():
    ctx = parse_asset_context({"universe": [{"name": "HYPE"}]}, [{}], "HYPE")
    assert ctx == {"funding_rate": 0.0, "open_interest": 0.0, "mark_price": 0.0}


def test_funding_spread_positive_when_hl_richer():
    # HL longs pay more than Binance longs -> HL crowd more long-biased (squeeze risk)
    assert funding_spread(0.000025, 0.000010) == pytest.approx(0.000015)


def test_funding_spread_negative_when_hl_cheaper():
    assert funding_spread(-0.00001, 0.00002) == pytest.approx(-0.00003)
