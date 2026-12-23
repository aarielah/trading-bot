"""Checks that real alpaca-py objects are read correctly. No network is used."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
from alpaca.trading.models import Calendar

from bot.broker import AlpacaBroker
from bot.data import AlpacaData


def test_session_minutes_since_open(cfg):
    client = SimpleNamespace(
        get_clock=lambda: SimpleNamespace(is_open=True, timestamp=datetime(2026, 12, 14, 14, 40, tzinfo=timezone.utc)),
        get_calendar=lambda request: [Calendar(date=d, open="09:30", close="16:00")
                                      for d in ("2026-12-11", "2026-12-14")])
    s = AlpacaBroker(cfg, client).session()
    assert str(s.previous) == "2026-12-11" and s.minutes_since_open == 10


def test_nested_stop_legs_are_found(cfg):
    def order(i, side, status, legs=None):
        return SimpleNamespace(id=i, client_order_id=i, symbol="SPY", side=side, type="limit", qty="1",
                               filled_qty="0", filled_avg_price=None, status=status, stop_price=None,
                               limit_price=None, submitted_at=None, filled_at=None, legs=legs)
    parent = order("p", "buy", "filled", [order("tp", "sell", "new"), order("sl", "sell", "held")])
    found = AlpacaBroker(cfg, SimpleNamespace(get_orders=lambda request: [parent])).orders()
    assert {o.id for o in found if o.is_open} == {"tp", "sl"}


def test_history_is_split_by_symbol(cfg):
    index = pd.MultiIndex.from_tuples([("SPY", pd.Timestamp("2026-12-11 05:00", tz="UTC"))],
                                      names=["symbol", "timestamp"])
    frame = pd.DataFrame({"open": [1], "high": [2], "low": [1], "close": [2], "volume": [9]}, index=index)
    adapter = AlpacaData.__new__(AlpacaData)
    adapter.cfg = cfg
    adapter.client = SimpleNamespace(get_stock_bars=lambda request: SimpleNamespace(df=frame))
    out = adapter.history(["SPY"], 10)
    assert out["SPY"].index[0] == pd.Timestamp("2026-12-11")
