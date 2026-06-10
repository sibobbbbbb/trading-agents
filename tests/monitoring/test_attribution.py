from datetime import datetime, timedelta, timezone

import pytest

from monitoring.attribution import (
    filter_recent,
    sentiment_bucket,
    attribution_by,
    rank_buckets,
    ta_bias_to_score,
)

NOW = datetime(2026, 6, 9, tzinfo=timezone.utc)


def _trade(pnl, exit_days_ago, arm="ta_plus_llm", entry=100.0, stop=98.0, size=1.0):
    return {
        "pnl_usdt": pnl,
        "entry_price": entry,
        "stop_loss": stop,
        "position_size": size,
        "decision_arm": arm,
        "exit_time": NOW - timedelta(days=exit_days_ago),
    }


def test_filter_recent_keeps_only_within_window():
    rows = [_trade(10, 1), _trade(-5, 8), _trade(3, 40)]
    recent7 = filter_recent(rows, NOW, 7)
    assert len(recent7) == 1
    recent30 = filter_recent(rows, NOW, 30)
    assert len(recent30) == 2


def test_filter_recent_excludes_open_trades_without_exit_time():
    rows = [_trade(10, 1), {"pnl_usdt": None, "exit_time": None}]
    assert len(filter_recent(rows, NOW, 7)) == 1


@pytest.mark.parametrize(
    "score,expected",
    [
        (0.5, "positive"),
        (0.21, "positive"),
        (0.2, "neutral"),
        (0.0, "neutral"),
        (-0.2, "neutral"),
        (-0.21, "negative"),
        (-0.8, "negative"),
    ],
)
def test_sentiment_bucket(score, expected):
    assert sentiment_bucket(score) == expected


def test_attribution_by_groups_and_computes_win_rate_per_group():
    rows = [
        _trade(10, 1, arm="ta_plus_llm"),
        _trade(-5, 2, arm="ta_plus_llm"),
        _trade(20, 1, arm="ta_only"),
    ]
    out = attribution_by(rows, "decision_arm")
    assert set(out.keys()) == {"ta_plus_llm", "ta_only"}
    assert out["ta_plus_llm"]["total_trades"] == 2
    assert out["ta_plus_llm"]["win_rate"] == pytest.approx(0.5)
    assert out["ta_only"]["win_rate"] == pytest.approx(1.0)


def test_attribution_by_missing_key_groups_under_unknown():
    rows = [{"pnl_usdt": 5, "entry_price": 100, "stop_loss": 98, "position_size": 1}]
    out = attribution_by(rows, "decision_arm")
    assert "unknown" in out


def test_rank_buckets_orders_by_metric_desc():
    attribution = {
        "ta_only": {"expectancy_usdt": 5.0, "total_trades": 10},
        "ta_plus_llm": {"expectancy_usdt": -1.0, "total_trades": 10},
    }
    ranked = rank_buckets(attribution, "expectancy_usdt")
    assert [label for label, _ in ranked] == ["ta_only", "ta_plus_llm"]


# ── GATE 4: TA bias → integer ta_score for signal_attribution ────────────────


@pytest.mark.parametrize("bias,expected", [
    ("BULLISH", 1),
    ("BEARISH", -1),
    ("NEUTRAL", 0),
    (None, 0),          # missing bias degrades to 0, never raises
    ("garbage", 0),
])
def test_ta_bias_to_score(bias, expected):
    assert ta_bias_to_score(bias) == expected
