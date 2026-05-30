from execution.sl_tp_manager import _breached


def test_long_stop_loss_breach():
    assert _breached("LONG", 95.0, stop_loss=96.0, take_profit=110.0) == "STOP_LOSS"


def test_long_take_profit_breach():
    assert _breached("LONG", 111.0, stop_loss=96.0, take_profit=110.0) == "TAKE_PROFIT"


def test_long_inside_range_no_breach():
    assert _breached("LONG", 100.0, stop_loss=96.0, take_profit=110.0) is None


def test_short_stop_loss_breach():
    assert _breached("SHORT", 105.0, stop_loss=104.0, take_profit=90.0) == "STOP_LOSS"


def test_short_take_profit_breach():
    assert _breached("SHORT", 89.0, stop_loss=104.0, take_profit=90.0) == "TAKE_PROFIT"


def test_short_inside_range_no_breach():
    assert _breached("SHORT", 100.0, stop_loss=104.0, take_profit=90.0) is None
