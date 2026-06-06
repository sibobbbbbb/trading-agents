import pytest

from ingestion.fred import (
    latest_two_values,
    classify_rate_regime,
)


# FRED observations come newest-first when sort_order=desc; "." marks a missing value.
OBS_DESC = [
    {"date": "2026-06-05", "value": "4.83"},
    {"date": "2026-06-04", "value": "4.83"},
    {"date": "2026-06-03", "value": "."},
    {"date": "2026-05-05", "value": "4.33"},
]


def test_latest_two_values_skips_missing_marker():
    latest, prev = latest_two_values(OBS_DESC)
    assert latest == pytest.approx(4.83)
    assert prev == pytest.approx(4.83)


def test_latest_two_values_empty_returns_none():
    assert latest_two_values([]) == (None, None)


def test_classify_rate_regime_rising_is_risk_off():
    # policy rate up materially -> tightening -> RISK_OFF
    assert classify_rate_regime(4.83, 4.33, threshold=0.10) == "RISK_OFF"


def test_classify_rate_regime_falling_is_risk_on():
    assert classify_rate_regime(4.33, 4.83, threshold=0.10) == "RISK_ON"


def test_classify_rate_regime_flat_is_neutral():
    assert classify_rate_regime(4.83, 4.83, threshold=0.10) == "NEUTRAL"


def test_classify_rate_regime_unknown_is_neutral():
    assert classify_rate_regime(None, 4.83) == "NEUTRAL"
    assert classify_rate_regime(4.83, None) == "NEUTRAL"
