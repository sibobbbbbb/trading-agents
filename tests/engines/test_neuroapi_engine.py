import asyncio

import pytest

from engines.neuroapi_engine import parse_neuro_response, fetch_neuro_signal
from engines.types import NeuroSignal


# Documented NeuroAPI managed shape (GET /v1/signals?asset=HYPE&type=composite).
NEURO_RESPONSE = {
    "score": 72,
    "whale_flow": "accumulating",
    "narrative": "HYPE buyback narrative gaining traction",
}


def test_parse_neuro_response_full():
    sig = parse_neuro_response(NEURO_RESPONSE)
    assert isinstance(sig, NeuroSignal)
    assert sig.score == pytest.approx(72.0)
    assert sig.whale_flow == "accumulating"
    assert sig.narrative == "HYPE buyback narrative gaining traction"


def test_parse_neuro_response_missing_fields_defaults():
    sig = parse_neuro_response({})
    assert sig.score == 0.0
    assert sig.whale_flow == "unknown"
    assert sig.narrative == ""


def test_parse_neuro_response_non_numeric_score_defaults_zero():
    sig = parse_neuro_response({"score": "n/a", "whale_flow": "neutral"})
    assert sig.score == 0.0
    assert sig.whale_flow == "neutral"


def test_parse_neuro_response_none_returns_none():
    assert parse_neuro_response(None) is None


def test_fetch_neuro_signal_returns_none_without_key(monkeypatch):
    # Strictly opt-in: no NEUROAPI_KEY -> no HTTP call, returns None.
    import config
    monkeypatch.setattr(config.settings, "neuroapi_key", "", raising=False)
    assert asyncio.run(fetch_neuro_signal("HYPEUSDT")) is None
