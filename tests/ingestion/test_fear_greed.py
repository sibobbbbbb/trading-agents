import pytest

from ingestion.fear_greed import (
    parse_fng_response,
    classify_fear_greed,
)


# Real shape of https://api.alternative.me/fng/?limit=1 (value comes back as a string).
FNG_RESPONSE = {
    "name": "Fear and Greed Index",
    "data": [
        {
            "value": "10",
            "value_classification": "Extreme Fear",
            "timestamp": "1780963200",
            "time_until_update": "30393",
        }
    ],
    "metadata": {"error": None},
}


def test_parse_fng_response_extracts_value_class_timestamp():
    out = parse_fng_response(FNG_RESPONSE)
    assert out == {"value": 10, "classification": "Extreme Fear", "timestamp": 1780963200}


def test_parse_fng_response_empty_data_returns_none():
    assert parse_fng_response({"data": []}) is None
    assert parse_fng_response({}) is None
    assert parse_fng_response(None) is None


def test_parse_fng_response_non_numeric_value_returns_none():
    assert parse_fng_response({"data": [{"value": "n/a"}]}) is None


@pytest.mark.parametrize(
    "value,expected",
    [
        (0, "EXTREME_FEAR"),
        (10, "EXTREME_FEAR"),
        (24, "EXTREME_FEAR"),
        (25, "FEAR"),
        (44, "FEAR"),
        (45, "NEUTRAL"),
        (50, "NEUTRAL"),
        (55, "NEUTRAL"),
        (56, "GREED"),
        (75, "GREED"),
        (76, "EXTREME_GREED"),
        (100, "EXTREME_GREED"),
    ],
)
def test_classify_fear_greed_bands(value, expected):
    assert classify_fear_greed(value) == expected


def test_classify_fear_greed_clamps_out_of_range():
    assert classify_fear_greed(-5) == "EXTREME_FEAR"
    assert classify_fear_greed(150) == "EXTREME_GREED"
