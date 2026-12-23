import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests

from bot import regime
from bot.broker import AlpacaBroker
from bot.config import LIVE_PHRASE
from bot.database import Database
from bot.engine import Engine
from bot.strategies import STRATEGIES, Strategy

from .conftest import SYMBOLS, FakeBroker, FakeData, position


def always(df):
    entry = df["close"] > 0
    return entry, ~entry


@pytest.fixture
def setup(cfg, bars, monkeypatch):
    """An engine with one approved always-buy strategy and a fake broker."""
    monkeypatch.setitem(STRATEGIES, "test", Strategy("test", always, ("trend",), ({},)))
    monkeypatch.setattr(regime, "classify", lambda b, v: b["close"].map(lambda _: "trend"))
    cfg.validated_path.write_text(json.dumps({
        "generated": datetime.now(timezone.utc).isoformat(), "source": "alpaca", "symbols": SYMBOLS,
        "strategies": {"test": {"approved": True, "params": {}, "out_of_sample": {"sharpe": 1}}}}))
    last = bars["SPY"].index[-1].date()
    broker = FakeBroker(last + timedelta(days=1), last)
    db = Database(cfg.db_path)
    db.set("enabled", True)
    return Engine(cfg, broker, FakeData(bars), db), broker, db


def test_buys_once_with_stop_and_no_duplicates(setup):
    engine, broker, db = setup
    engine.cycle()
    assert len(broker.submitted) == 2
    for _, qty, limit, stop, target in broker.submitted:
        assert stop < limit < target and qty * (limit - stop) <= 500
    db.set("entered_on", "")  # even if the engine forgets it ran, orders are not repeated
    engine.cycle()
    assert len(broker.submitted) == 2


@pytest.mark.parametrize("change", ["disabled", "stale", "closed", "daily_loss"])
def test_conditions_that_block_buying(setup, change):
    engine, broker, db = setup
    if change == "disabled":
        db.set("enabled", False)
    if change == "stale":
        engine.data.age = 600
    if change == "closed":
        broker.sess.is_open = False
    if change == "daily_loss":
        broker.acct.equity = 97_000
    engine.cycle()
    assert broker.submitted == []


def test_no_approved_strategy_means_no_trade(setup):
    engine, broker, _ = setup
    engine.cfg.validated_path.unlink()
    engine.cycle()
    assert broker.submitted == []


def test_drawdown_triggers_emergency(setup):
    engine, broker, db = setup
    db.set("peak_equity", 120_000)
    broker.pos = [position()]
    assert engine.cycle() == "halted"
    assert broker.closed == ["SPY"] and db.get("halted") and not db.get("enabled")


def test_emergency_while_closed_keeps_stop_until_open(setup):
    engine, broker, db = setup
    broker.sess.is_open = False
    broker.pos = [position()]
    stop = broker.sell_stop("SPY", 10, 90, "s")
    engine.emergency("test")
    assert stop.is_open and broker.closed == []
    broker.sess.is_open = True
    engine.cycle()
    assert broker.closed == ["SPY"]


def test_unprotected_position_gets_a_stop(setup):
    engine, broker, db = setup
    db.set("enabled", False)
    db.set("managed_on", str(broker.sess.today))
    broker.pos = [position()]
    engine.cycle()
    engine.cycle()
    stops = [o for o in broker.book if o.stop_price > 0 and o.is_open]
    assert len(stops) == 1 and stops[0].qty == 10 and stops[0].stop_price == 88


def test_live_needs_explicit_authorisation(setup):
    engine, broker, _ = setup
    engine.cfg.paper = False
    engine.cycle()
    assert broker.submitted == []
    assert not engine.authorise_live("ENABLE LIVE TRADING")  # env phrase missing
    engine.cfg.live_confirm = LIVE_PHRASE
    assert not engine.authorise_live("yes")
    assert engine.authorise_live("ENABLE LIVE TRADING")
    engine.cycle()
    assert len(broker.submitted) == 2


def test_run_loop_survives_errors(setup):
    engine, broker, db = setup
    broker.session = lambda: (_ for _ in ()).throw(requests.ConnectionError("down"))
    engine.run(sleep=lambda _: None, max_cycles=3)
    assert engine.errors == 3
    assert db.query("SELECT * FROM events WHERE level='ERROR'")


def test_closed_trade_profit(setup):
    _, broker, db = setup
    for i, (side, price) in enumerate([("buy", 100), ("sell", 110)]):
        o = broker._add(f"c{i}", "SPY", side, 5)
        o.filled_qty, o.filled_price, o.filled_at = 5, price, f"2026-01-0{i + 1}"
        db.upsert_order(o)
    assert db.closed_trades()[0]["pnl"] == 50


# ---- the real Alpaca wrapper, with a fake HTTP client ----
def fake_order(request):
    return SimpleNamespace(id="1", client_order_id=request.client_order_id, symbol=request.symbol,
                           side=request.side, type=request.type, qty=request.qty, filled_qty=0,
                           filled_avg_price=None, status="new", stop_price=None, limit_price=None,
                           submitted_at=None, filled_at=None)


class FlakyClient:
    """Accepts the order, then loses the reply."""

    def __init__(self):
        self.sent = []

    def submit_order(self, request):
        self.sent.append(request)
        raise requests.Timeout()

    def get_order_by_client_id(self, client_id):
        return fake_order(self.sent[0])


def test_lost_reply_does_not_resubmit_and_bracket_is_complete(cfg):
    client = FlakyClient()
    order = AlpacaBroker(cfg, client).buy_bracket("SPY", 2, 100.0, 95.0, 115.0, "abc")
    assert order.client_order_id == "abc" and len(client.sent) == 1
    sent = client.sent[0]
    assert sent.order_class.value == "bracket" and sent.stop_loss.stop_price == 95
    assert sent.take_profit.limit_price == 115 and sent.time_in_force.value == "gtc"


def test_reads_are_retried(cfg):
    calls = []

    def get_account():
        calls.append(1)
        if len(calls) < 3:
            raise requests.ConnectionError()
        return SimpleNamespace(equity="1", last_equity="1", cash="1", trading_blocked=False,
                               account_blocked=False)

    from bot import retry
    original = retry.with_retry.__defaults__
    retry.with_retry.__defaults__ = (4, 0, lambda _: None)
    try:
        assert AlpacaBroker(cfg, SimpleNamespace(get_account=get_account)).account().equity == 1
    finally:
        retry.with_retry.__defaults__ = original
    assert len(calls) == 3
