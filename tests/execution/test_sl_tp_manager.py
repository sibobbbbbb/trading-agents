import sys
from unittest.mock import MagicMock

# sl_tp_manager imports execution.order_executor → ccxt.pro and redis.asyncio
for _mod in ("ccxt", "ccxt.pro", "redis", "redis.asyncio", "asyncpg"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

from execution.sl_tp_manager import _breached, _infer_exit_reason


# ── _infer_exit_reason (A4) ───────────────────────────────────────────────────────

def test_infer_sl_hit_long_at_stop():
    assert _infer_exit_reason("LONG", exit_price=95.0, stop_loss=96.0, take_profit=110.0) == "sl_hit"


def test_infer_sl_hit_long_within_tolerance():
    # exit 97 vs SL 96 → 1.04% above SL → within 1.5% tol → sl_hit
    assert _infer_exit_reason("LONG", exit_price=97.0, stop_loss=96.0, take_profit=110.0) == "sl_hit"


def test_infer_tp_hit_long():
    assert _infer_exit_reason("LONG", exit_price=110.0, stop_loss=90.0, take_profit=110.0) == "tp_hit"


def test_infer_tp_hit_long_within_tolerance():
    # exit 108.5 vs TP 110 → 1.36% below TP → within 1.5% tol → tp_hit
    assert _infer_exit_reason("LONG", exit_price=108.5, stop_loss=90.0, take_profit=110.0) == "tp_hit"


def test_infer_manual_close_long_midprice():
    # price between SL and TP with no tolerance match → manual_close
    assert _infer_exit_reason("LONG", exit_price=100.0, stop_loss=90.0, take_profit=110.0) == "manual_close"


def test_infer_sl_hit_short():
    assert _infer_exit_reason("SHORT", exit_price=105.0, stop_loss=104.0, take_profit=90.0) == "sl_hit"


def test_infer_tp_hit_short():
    assert _infer_exit_reason("SHORT", exit_price=89.0, stop_loss=104.0, take_profit=90.0) == "tp_hit"


def test_infer_manual_close_short_midprice():
    assert _infer_exit_reason("SHORT", exit_price=98.0, stop_loss=105.0, take_profit=90.0) == "manual_close"


# ── _breached (existing) ──────────────────────────────────────────────────────────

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
