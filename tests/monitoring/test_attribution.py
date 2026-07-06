from datetime import datetime, timedelta, timezone

import pytest

from monitoring.attribution import (
    filter_recent,
    attribution_by,
    rank_buckets,
)

NOW = datetime(2026, 6, 9, tzinfo=timezone.utc)


def _trade(pnl, exit_days_ago, direction="LONG", entry=100.0, stop=98.0, size=1.0):
    return {
        "pnl_usdt": pnl,
        "entry_price": entry,
        "stop_loss": stop,
        "position_size": size,
        "direction": direction,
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


def test_attribution_by_groups_and_computes_win_rate_per_group():
    rows = [
        _trade(10, 1, direction="LONG"),
        _trade(-5, 2, direction="LONG"),
        _trade(20, 1, direction="SHORT"),
    ]
    out = attribution_by(rows, "direction")
    assert set(out.keys()) == {"LONG", "SHORT"}
    assert out["LONG"]["total_trades"] == 2
    assert out["LONG"]["win_rate"] == pytest.approx(0.5)
    assert out["SHORT"]["win_rate"] == pytest.approx(1.0)


def test_attribution_by_missing_key_groups_under_unknown():
    rows = [{"pnl_usdt": 5, "entry_price": 100, "stop_loss": 98, "position_size": 1}]
    out = attribution_by(rows, "direction")
    assert "unknown" in out


def test_rank_buckets_orders_by_metric_desc():
    attribution = {
        "LONG": {"expectancy_usdt": 5.0, "total_trades": 10},
        "SHORT": {"expectancy_usdt": -1.0, "total_trades": 10},
    }
    ranked = rank_buckets(attribution, "expectancy_usdt")
    assert [label for label, _ in ranked] == ["LONG", "SHORT"]
