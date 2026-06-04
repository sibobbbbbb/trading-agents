from datetime import datetime, timezone

from backtest.walkforward import split_folds, tag_regime


def _dt(day: int) -> datetime:
    return datetime(2024, 1, day, tzinfo=timezone.utc)


def test_split_folds_count_and_test_after_train():
    folds = split_folds(_dt(1), _dt(13), folds=6)
    assert len(folds) == 6
    for f in folds:
        # test window starts at/after train end, and is non-empty
        assert f.test_start >= f.train_end
        assert f.test_end > f.test_start
        # train precedes test
        assert f.train_start < f.train_end


def test_split_folds_test_windows_non_overlapping_and_ordered():
    folds = split_folds(_dt(1), _dt(13), folds=6)
    for a, b in zip(folds, folds[1:]):
        assert a.test_end <= b.test_start  # no overlap, strictly sequential


def test_split_folds_no_fold_uses_its_own_future():
    # every fold's train window must end no later than its test window starts
    for f in split_folds(_dt(1), _dt(31), folds=5):
        assert f.train_end <= f.test_start


def test_regime_trending_up():
    closes = [100.0 + i for i in range(300)]  # steady climb
    assert tag_regime(closes) == "trending_up"


def test_regime_trending_down():
    closes = [400.0 - i for i in range(300)]  # steady fall
    assert tag_regime(closes) == "trending_down"


def test_regime_chop():
    # oscillating around a flat mean -> no net drift
    closes = [100.0 + (5 if i % 2 == 0 else -5) for i in range(300)]
    assert tag_regime(closes) == "chop"
