import copy
from datetime import datetime, timezone

import pytest

from bot.broker import Account, Order, Position, Session
from bot.config import load_config
from bot.data import Quote, synthetic_data

SYMBOLS = ["SPY", "QQQ"]


@pytest.fixture
def cfg(tmp_path):
    c = copy.deepcopy(load_config(env=False))
    c.universe = {"symbols": SYMBOLS, "benchmark": "SPY"}
    c.data_dir, c.log_dir = tmp_path, tmp_path
    return c


@pytest.fixture(scope="session")
def bars():
    return synthetic_data(SYMBOLS, days=700)


class FakeBroker:
    """An in-memory stand-in for Alpaca."""

    def __init__(self, session_date, previous, is_open=True):
        self.acct = Account(100_000, 100_000, 100_000)
        self.pos, self.book, self.submitted, self.closed = [], [], [], []
        self.sess = Session(is_open, session_date, previous, 10)

    def account(self): return self.acct
    def positions(self): return list(self.pos)
    def orders(self): return list(self.book)
    def session(self): return self.sess

    def _add(self, client_id, symbol, side, qty, **kw):
        order = Order(f"id{len(self.book)}", client_id, symbol, side, "x", qty, 0, 0, "new",
                      submitted_at=datetime.now(timezone.utc), **kw)
        self.book.append(order)
        return order

    def buy_bracket(self, symbol, qty, limit, stop, target, client_id):
        self.submitted.append((symbol, qty, limit, stop, target))
        return self._add(client_id, symbol, "buy", qty, limit_price=limit)

    def sell_stop(self, symbol, qty, stop, client_id):
        return self._add(client_id, symbol, "sell", qty, stop_price=stop)

    def cancel(self, order_id):
        for o in self.book:
            if o.id == order_id:
                o.status = "canceled"

    def raise_stop(self, order_id, stop):
        next(o for o in self.book if o.id == order_id).stop_price = stop

    def close(self, symbol):
        self.closed.append(symbol)
        self.pos = [p for p in self.pos if p.symbol != symbol]

    def close_all(self):
        for p in list(self.pos):
            self.close(p.symbol)


class FakeData:
    def __init__(self, bars, age=0):
        self.bars, self.age = bars, age

    def history(self, symbols, days):
        return {s: self.bars[s] for s in symbols if s in self.bars}

    def quotes(self, symbols):
        from datetime import timedelta
        when = datetime.now(timezone.utc) - timedelta(seconds=self.age)
        out = {}
        for s in symbols:
            price = float(self.bars[s]["close"].iloc[-1])
            out[s] = Quote(price * 0.9999, price * 1.0001, when)
        return out


def position(symbol="SPY", qty=10, entry=100.0, price=100.0):
    return Position(symbol, qty, entry, price, qty * price)
