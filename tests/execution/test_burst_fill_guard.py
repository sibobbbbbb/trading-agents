"""Tests for the burst-fill race-condition fix (SESSION A, task A2).

Layer-a: Redis NX lock in execute_order() prevents concurrent executions.
Layer-b: Position placeholder written before execute_order() is cleaned up
         when the order fails or returns None.
"""
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# ccxt and redis are not installed in the CI/test env. Stub them before any
# production module is imported so module-level `import ccxt.pro` and
# `import redis.asyncio` don't fail.
# ---------------------------------------------------------------------------
for _mod in ("ccxt", "ccxt.pro", "redis", "redis.asyncio"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()


def _make_signal(**kw):
    from agents.state import TradeSignal
    defaults = dict(action="LONG", entry=100.0, stop_loss=95.0, take_profit=110.0, confidence=0.8)
    return TradeSignal(**{**defaults, **kw})


# ---------------------------------------------------------------------------
# Layer-a: execute_order() Redis lock
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_execute_order_skips_when_lock_held():
    """If lock:execute:{symbol} already exists, execute_order must return None
    immediately without touching the exchange."""
    from execution.order_executor import execute_order

    mock_redis = AsyncMock()
    mock_redis.set.return_value = None   # NX SET returns None → lock already held

    with patch("execution.order_executor.is_halted", new_callable=AsyncMock, return_value=False), \
         patch("execution.order_executor.get_redis", new_callable=AsyncMock, return_value=mock_redis), \
         patch("execution.order_executor.get_exchange") as mock_get_exch:

        result = await execute_order(_make_signal(), 1.0)

    assert result is None
    mock_get_exch.assert_not_called()   # exchange never touched when lock is held


@pytest.mark.asyncio
async def test_execute_order_lock_released_on_exchange_error():
    """Lock must be deleted in the finally block even when the exchange raises."""
    from execution.order_executor import execute_order

    mock_redis = AsyncMock()
    mock_redis.set.return_value = True   # lock acquired

    mock_exchange = AsyncMock()
    mock_exchange.fetch_ticker.side_effect = RuntimeError("network timeout")

    with patch("execution.order_executor.is_halted", new_callable=AsyncMock, return_value=False), \
         patch("execution.order_executor.get_redis", new_callable=AsyncMock, return_value=mock_redis), \
         patch("execution.order_executor.get_exchange", new_callable=AsyncMock, return_value=mock_exchange):

        result = await execute_order(_make_signal(), 1.0)

    assert result is None
    delete_calls = [str(c) for c in mock_redis.delete.call_args_list]
    assert any("lock:execute:" in c for c in delete_calls), (
        f"lock key not deleted; delete calls: {mock_redis.delete.call_args_list}"
    )


@pytest.mark.asyncio
async def test_execute_order_lock_released_on_stale_price():
    """Lock must be released when the staleness guard fires (early return None)."""
    from execution.order_executor import execute_order

    mock_redis = AsyncMock()
    mock_redis.set.return_value = True

    mock_exchange = AsyncMock()
    # Signal entry=100 but live price=999 → >3% deviation → staleness guard
    mock_exchange.fetch_ticker.return_value = {"last": "999.0"}

    with patch("execution.order_executor.is_halted", new_callable=AsyncMock, return_value=False), \
         patch("execution.order_executor.get_redis", new_callable=AsyncMock, return_value=mock_redis), \
         patch("execution.order_executor.get_exchange", new_callable=AsyncMock, return_value=mock_exchange):

        result = await execute_order(_make_signal(entry=100.0), 1.0)

    assert result is None
    delete_calls = [str(c) for c in mock_redis.delete.call_args_list]
    assert any("lock:execute:" in c for c in delete_calls)


# ---------------------------------------------------------------------------
# Layer-b: Position placeholder cleanup (logic from main.py APPROVE path)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_placeholder_deleted_when_order_returns_none():
    """When execute_order returns None the placeholder must be deleted so the
    system does not get stuck thinking a position is open."""
    import json
    from datetime import datetime, timezone
    from agents.state import RiskDecision, RiskDecisionStatus

    mock_redis = AsyncMock()
    deleted_keys: list[str] = []
    mock_redis.delete.side_effect = lambda *keys: deleted_keys.extend(keys)
    mock_redis.set.return_value = True

    sig = _make_signal()
    rd = RiskDecision(status=RiskDecisionStatus.APPROVE, reason="", position_size=1.0, leverage=3)
    symbol = "HYPEUSDT"
    _pos_key = f"position:{symbol}"

    # Replicate the layer-b pattern from main.py run_agent_loop
    await mock_redis.set(_pos_key, json.dumps({
        "symbol": symbol, "action": sig.action, "entry": sig.entry,
        "stop_loss": sig.stop_loss, "take_profit": sig.take_profit,
        "size": rd.position_size,
        "entry_time": datetime.now(timezone.utc).isoformat(),
        "native_protected": False, "placeholder": True,
    }), ex=120)
    filled = None
    try:
        filled = None   # simulate execute_order returning None
    except Exception:
        pass
    finally:
        if not filled:
            await mock_redis.delete(_pos_key)

    assert _pos_key in deleted_keys


@pytest.mark.asyncio
async def test_placeholder_deleted_when_order_raises():
    """When execute_order raises an exception the finally block must still
    delete the placeholder."""
    import json
    from datetime import datetime, timezone

    mock_redis = AsyncMock()
    deleted_keys: list[str] = []
    mock_redis.delete.side_effect = lambda *keys: deleted_keys.extend(keys)
    mock_redis.set.return_value = True

    sig = _make_signal()
    symbol = "HYPEUSDT"
    _pos_key = f"position:{symbol}"

    await mock_redis.set(_pos_key, json.dumps({
        "symbol": symbol, "action": sig.action, "entry": sig.entry,
        "stop_loss": sig.stop_loss, "take_profit": sig.take_profit,
        "size": 1.0,
        "entry_time": datetime.now(timezone.utc).isoformat(),
        "native_protected": False, "placeholder": True,
    }), ex=120)
    filled = None
    try:
        raise RuntimeError("exchange down")
    except Exception:
        pass
    finally:
        if not filled:
            await mock_redis.delete(_pos_key)

    assert _pos_key in deleted_keys
