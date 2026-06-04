import pytest

from agents.state import TradeSignal
from execution.paper_broker import PaperBroker

FEE = 0.0004  # PaperBroker taker fee per side


class FakeRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v):
        self.d[k] = str(v)

    async def delete(self, k):
        self.d.pop(k, None)


def _sig(action="LONG", entry=100.0, sl=99.0, tp=102.0):
    return TradeSignal(action=action, entry=entry, stop_loss=sl, take_profit=tp, confidence=0.8)


@pytest.mark.asyncio
async def test_initial_balance():
    b = PaperBroker(FakeRedis(), slip_frac=0.0, initial_balance=1000.0)
    assert await b.balance() == 1000.0


@pytest.mark.asyncio
async def test_open_applies_entry_slippage_long():
    b = PaperBroker(FakeRedis(), slip_frac=0.0015, initial_balance=1000.0)
    pos = await b.open(_sig("LONG"), size=1.0, mark_price=100.0)
    assert pos["entry"] == pytest.approx(100.15)   # buys higher
    assert pos["paper"] is True
    assert pos["native_protected"] is False


@pytest.mark.asyncio
async def test_open_deducts_entry_fee():
    fake = FakeRedis()
    b = PaperBroker(fake, slip_frac=0.0, initial_balance=1000.0)
    await b.open(_sig("LONG"), size=2.0, mark_price=100.0)
    # entry fee = fill(100) * size(2) * FEE
    assert await b.balance() == pytest.approx(1000.0 - 100.0 * 2.0 * FEE)


@pytest.mark.asyncio
async def test_settle_take_profit_long_is_profit_and_updates_balance():
    b = PaperBroker(FakeRedis(), slip_frac=0.0, initial_balance=1000.0)
    pos = await b.open(_sig("LONG", entry=100.0, sl=99.0, tp=102.0), size=1.0, mark_price=100.0)
    start = await b.balance()
    pnl = await b.settle(pos, exit_level=pos["take_profit"])
    assert pnl > 0
    assert await b.balance() == pytest.approx(start + pnl)


@pytest.mark.asyncio
async def test_settle_stop_loss_long_is_loss():
    b = PaperBroker(FakeRedis(), slip_frac=0.0, initial_balance=1000.0)
    pos = await b.open(_sig("LONG", entry=100.0, sl=99.0, tp=102.0), size=1.0, mark_price=100.0)
    pnl = await b.settle(pos, exit_level=pos["stop_loss"])
    assert pnl < 0


@pytest.mark.asyncio
async def test_funding_reduces_balance_for_long_positive_rate():
    b = PaperBroker(FakeRedis(), slip_frac=0.0, initial_balance=1000.0)
    pos = await b.open(_sig("LONG"), size=1.0, mark_price=100.0)
    bal = await b.balance()
    await b.apply_funding(pos, mark_price=100.0, funding_rate=0.001)  # long pays
    assert await b.balance() == pytest.approx(bal - 100.0 * 0.001)
