"""GATE 6 — edge-case hardening: every external dependency must degrade gracefully.

These simulate transport/integration FAILURES (HTTP 500/401, empty feeds, a DB error)
rather than the parse-level cases the per-module tests already cover. Each asserts the
agent loop's contract: a failure returns a safe default / None and NEVER raises out of
the fetcher, so a single bad dependency can't crash the 5-minute cycle.
"""
import asyncio
import json

import httpx
import pytest


class _FakeResp:
    def __init__(self, status=200, json_data=None, text="x"):
        self.status_code = status
        self._json = json_data
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("http error", request=None, response=None)

    def json(self):
        return self._json


class _FakeClient:
    """Stand-in for httpx.AsyncClient(...) used as an async context manager."""
    def __init__(self, resp=None, exc=None):
        self._resp = resp
        self._exc = exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def _do(self, *a, **k):
        if self._exc:
            raise self._exc
        return self._resp

    get = _do
    post = _do


def _patch_httpx(monkeypatch, module, resp=None, exc=None):
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: _FakeClient(resp, exc))


# ── Scenario 1: Fear & Greed API returns 500 ─────────────────────────────────

def test_fear_greed_http_500_degrades_to_none(monkeypatch):
    import ingestion.fear_greed as fg
    _patch_httpx(monkeypatch, fg, resp=_FakeResp(status=500))
    assert asyncio.run(fg.fetch_fear_greed()) is None


def test_fear_greed_connect_error_degrades_to_none(monkeypatch):
    import ingestion.fear_greed as fg
    _patch_httpx(monkeypatch, fg, exc=httpx.ConnectError("boom"))
    assert asyncio.run(fg.fetch_fear_greed()) is None


# ── Scenario 2: Hyperliquid returns empty recentTrades ───────────────────────

def test_onchain_empty_recent_trades_degrades_to_neutral(monkeypatch):
    import ingestion.hyperliquid as hl
    from engines.onchain_engine import build_onchain_signal
    # Every /info POST returns an empty list (no trades, no asset ctxs).
    _patch_httpx(monkeypatch, hl, resp=_FakeResp(json_data=[]))
    sig = asyncio.run(build_onchain_signal("HYPEUSDT"))
    assert sig.score == 0
    assert sig.cascade_side == "NONE"
    assert sig.flow_imbalance == 0.0
    assert sig.trade_count == 0


def test_onchain_http_500_degrades_to_neutral(monkeypatch):
    import ingestion.hyperliquid as hl
    from engines.onchain_engine import build_onchain_signal
    _patch_httpx(monkeypatch, hl, resp=_FakeResp(status=500))
    sig = asyncio.run(build_onchain_signal("HYPEUSDT"))
    assert sig.score == 0 and sig.cascade_side == "NONE" and sig.trade_count == 0


# ── Scenario 3: WhaleEngine finds zero prints above threshold ────────────────

def test_whale_no_large_prints_degrades_to_neutral(monkeypatch):
    import ingestion.hyperliquid as hl
    from engines.whale_engine import build_whale_signal
    # Real-shaped trades, but all far below the 50k whale threshold.
    small = [{"side": "B", "px": "10.0", "sz": "1.0", "time": 1, "users": []} for _ in range(5)]
    _patch_httpx(monkeypatch, hl, resp=_FakeResp(json_data=small))
    sig = asyncio.run(build_whale_signal("HYPEUSDT", 50_000.0))
    assert sig.whale_count == 0
    assert sig.score == 0
    assert sig.long_pct == 0.5 and sig.short_pct == 0.5


def test_whale_empty_feed_degrades_to_neutral(monkeypatch):
    import ingestion.hyperliquid as hl
    from engines.whale_engine import build_whale_signal
    _patch_httpx(monkeypatch, hl, resp=_FakeResp(json_data=[]))
    sig = asyncio.run(build_whale_signal("HYPEUSDT"))
    assert sig.whale_count == 0 and sig.score == 0


# ── Scenario 4: signal_attribution INSERT fails (DB error) ───────────────────

class _FakeConn:
    """fetchval (trade insert) succeeds; execute (attribution insert) blows up."""
    def __init__(self):
        self.trade_recorded = False

    async def fetchval(self, *a, **k):
        self.trade_recorded = True
        return 123  # trade_id

    async def execute(self, *a, **k):
        raise RuntimeError("DB down: signal_attribution INSERT failed")


class _FakeAcquire:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *a):
        return False


class _FakePool:
    def __init__(self, conn):
        self._conn = conn

    def acquire(self):
        return _FakeAcquire(self._conn)


class _FakeRedis:
    def __init__(self, payload):
        self._payload = payload
        self.deleted = False

    async def get(self, *a, **k):
        return self._payload

    async def delete(self, *a, **k):
        self.deleted = True


def test_attribution_insert_failure_does_not_lose_trade_or_raise(monkeypatch):
    import execution.sl_tp_manager as sl
    conn = _FakeConn()

    async def fake_pool():
        return _FakePool(conn)

    async def fake_redis():
        return _FakeRedis(json.dumps({"ta_bias": "BULLISH", "ta_score": 1, "net_score": 3,
                                      "llm_confidence": 0.8, "trade_action": "LONG"}))

    monkeypatch.setattr(sl, "get_pool", fake_pool)
    monkeypatch.setattr(sl, "get_redis", fake_redis)

    pos = {"entry": 50.0, "size": 1.0, "action": "LONG", "stop_loss": 49.0,
           "take_profit": 52.0, "entry_time": "2026-06-10T00:00:00+00:00"}
    # Must NOT raise even though the attribution INSERT throws — trade is still recorded.
    asyncio.run(sl._record_closed_trade(pos, exit_price=51.0, run_mode="paper"))
    assert conn.trade_recorded is True


# ── Scenario 5: NEUROAPI_KEY set but endpoint returns 401 ────────────────────

def test_neuro_signal_401_degrades_to_none(monkeypatch):
    import engines.neuroapi_engine as ne
    import config
    monkeypatch.setattr(config.settings, "neuroapi_key", "test-key-set", raising=False)
    _patch_httpx(monkeypatch, ne, resp=_FakeResp(status=401))
    assert asyncio.run(ne.fetch_neuro_signal("HYPEUSDT")) is None


def test_neuro_signal_connect_error_degrades_to_none(monkeypatch):
    import engines.neuroapi_engine as ne
    import config
    monkeypatch.setattr(config.settings, "neuroapi_key", "test-key-set", raising=False)
    _patch_httpx(monkeypatch, ne, exc=httpx.ConnectError("dns fail"))
    assert asyncio.run(ne.fetch_neuro_signal("HYPEUSDT")) is None
