"""Thin wrapper around Alpaca. The engine only sees the plain objects defined here."""
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .data import NY
from .retry import with_retry

log = logging.getLogger("bot")
DONE = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}


@dataclass
class Account:
    equity: float
    previous_equity: float
    cash: float
    blocked: bool = False


@dataclass
class Position:
    symbol: str
    qty: float
    entry: float
    price: float
    market_value: float


@dataclass
class Order:
    id: str
    client_order_id: str
    symbol: str
    side: str
    type: str
    qty: float
    filled_qty: float
    filled_price: float
    status: str
    stop_price: float = 0.0
    limit_price: float = 0.0
    submitted_at: datetime = None
    filled_at: datetime = None

    @property
    def is_open(self):
        return self.status not in DONE


@dataclass
class Session:
    is_open: bool
    today: date
    previous: date
    minutes_since_open: float


def _value(x):
    return getattr(x, "value", x)


def _order(o):
    return Order(str(o.id), o.client_order_id, o.symbol, _value(o.side), _value(o.type),
                 float(o.qty or 0), float(o.filled_qty or 0), float(o.filled_avg_price or 0),
                 _value(o.status), float(o.stop_price or 0), float(o.limit_price or 0),
                 o.submitted_at, o.filled_at)


class AlpacaBroker:
    def __init__(self, cfg, client=None, sleep=time.sleep):
        if client is None:
            from alpaca.trading.client import TradingClient
            client = TradingClient(cfg.api_key, cfg.secret_key, paper=cfg.paper)
        self.client, self.sleep = client, sleep

    # ---- reads (safe to retry) ----
    def account(self):
        a = with_retry(self.client.get_account)
        return Account(float(a.equity), float(a.last_equity), float(a.cash),
                       bool(a.trading_blocked or a.account_blocked))

    def positions(self):
        out = []
        for p in with_retry(self.client.get_all_positions):
            out.append(Position(p.symbol, float(p.qty), float(p.avg_entry_price),
                                float(p.current_price), float(p.market_value)))
        return out

    def orders(self):
        """Recent orders INCLUDING the stop/target legs attached to bracket orders."""
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest
        request = GetOrdersRequest(status=QueryOrderStatus.ALL, limit=500, nested=True)
        found = {}
        for parent in with_retry(self.client.get_orders, request):
            for o in [parent, *(parent.legs or [])]:
                found[str(o.id)] = _order(o)
        return list(found.values())

    def session(self):
        from alpaca.trading.requests import GetCalendarRequest
        clock = with_retry(self.client.get_clock)
        now = clock.timestamp.astimezone(NY)
        request = GetCalendarRequest(start=now.date() - timedelta(days=12), end=now.date())
        days = with_retry(self.client.get_calendar, request)
        previous = max(d.date for d in days if d.date < now.date())
        minutes = 0.0
        for d in days:
            if d.date == now.date():
                minutes = (now.replace(tzinfo=None) - d.open).total_seconds() / 60
        return Session(clock.is_open, now.date(), previous, minutes)

    # ---- writes (never blindly retried) ----
    def _submit(self, request):
        try:
            return _order(self.client.submit_order(request))
        except Exception as error:
            # The order may have reached Alpaca even though the reply was lost: look before failing.
            try:
                found = _order(self.client.get_order_by_client_id(request.client_order_id))
            except Exception:
                raise error
            log.warning("Order %s already exists at the broker", request.client_order_id)
            return found

    def buy_bracket(self, symbol, qty, limit, stop, target, client_id):
        """Buy with a stop-loss and take-profit that live at the broker, even if this computer is off."""
        from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest, StopLossRequest, TakeProfitRequest
        return self._submit(LimitOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.BUY, limit_price=limit,
            time_in_force=TimeInForce.GTC, order_class=OrderClass.BRACKET,
            stop_loss=StopLossRequest(stop_price=stop),
            take_profit=TakeProfitRequest(limit_price=target), client_order_id=client_id))

    def sell_stop(self, symbol, qty, stop, client_id):
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import StopOrderRequest
        return self._submit(StopOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.SELL, stop_price=stop,
            time_in_force=TimeInForce.GTC, client_order_id=client_id))

    def raise_stop(self, order_id, stop):
        from alpaca.trading.requests import ReplaceOrderRequest
        self.client.replace_order_by_id(order_id, ReplaceOrderRequest(stop_price=stop))

    def cancel(self, order_id):
        self.client.cancel_order_by_id(order_id)

    def close(self, symbol, wait_seconds=10):
        """Cancel this symbol's orders, wait until the shares are free, then sell at market."""
        for o in self.orders():
            if o.symbol == symbol and o.is_open:
                try:
                    self.cancel(o.id)
                except Exception as error:  # the other half of a bracket cancels itself
                    log.info("Cancel %s: %s", symbol, type(error).__name__)
        for _ in range(int(wait_seconds * 2)):
            if not any(o.symbol == symbol and o.is_open for o in self.orders()):
                break
            self.sleep(0.5)
        self.client.close_position(symbol)

    def close_all(self):
        self.client.close_all_positions(cancel_orders=True)
