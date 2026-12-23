"""The live/paper trading loop.

Safety order in every cycle: kill switch -> account limits -> protect positions -> exits -> entries.
"""
import logging
import time
from datetime import datetime, timedelta, timezone

from . import indicators as ta
from . import regime, risk, scanner, validation
from .config import LIVE_PHRASE
from .strategies import STRATEGIES

log = logging.getLogger("bot")


class Engine:
    def __init__(self, cfg, broker, data, db, now=lambda: datetime.now(timezone.utc)):
        self.cfg, self.broker, self.data, self.db, self.now = cfg, broker, data, db, now
        self.errors = 0

    def note(self, message, level="INFO"):
        log.log(getattr(logging, level), message)
        self.db.event(level, message)

    # ---- authorisation and controls ----
    def live_authorised(self):
        if self.cfg.paper:
            return True
        until = self.db.get("live_authorised_until")
        return (self.cfg.live_confirm == LIVE_PHRASE and until is not None
                and datetime.fromisoformat(until) > self.now())

    def authorise_live(self, typed, hours=24):
        if self.cfg.paper or self.cfg.live_confirm != LIVE_PHRASE or typed != "ENABLE LIVE TRADING":
            return False
        self.db.set("live_authorised_until", (self.now() + timedelta(hours=hours)).isoformat())
        self.note(f"Live trading authorised by user for {hours} hours", "WARNING")
        return True

    def emergency(self, reason):
        """Stop buying, sell everything (as soon as the market is open) and stay stopped."""
        self.db.set("halted", reason)
        self.db.set("enabled", False)
        self.db.set("liquidate", True)
        self.note(f"EMERGENCY SHUTDOWN: {reason}", "CRITICAL")
        self._liquidate()

    def _liquidate(self):
        is_open = self.broker.session().is_open
        for o in self.broker.orders():
            if o.is_open and o.side == "buy":
                self.broker.cancel(o.id)
        if not is_open:
            return  # keep protective stops in place; sell when the market opens
        if self.broker.positions():
            self.broker.close_all()  # checked again next cycle until nothing is left
        else:
            self.db.set("liquidate", False)

    def reset_halt(self):
        if self.broker.positions():
            raise RuntimeError("Positions are still open; wait until they are closed")
        self.db.set("halted", "")
        self.db.set("liquidate", False)
        self.db.set("peak_equity", self.broker.account().equity)
        self.note("Emergency halt reset by user", "WARNING")

    # ---- reconciliation ----
    def reconcile(self):
        """The broker is the source of truth. Copy its state into our database."""
        orders, positions = self.broker.orders(), self.broker.positions()
        for o in orders:
            self.db.upsert_order(o)
        held = {p.symbol for p in positions}
        pending = {o.symbol for o in orders if o.is_open and o.side == "buy"}
        for row in self.db.query("SELECT symbol FROM positions"):
            if row["symbol"] not in held | pending:
                self.db.execute("DELETE FROM positions WHERE symbol=?", (row["symbol"],))
        return orders, positions

    def cancel_stale_entries(self, orders):
        limit = timedelta(minutes=self.cfg.engine["cancel_unfilled_minutes"])
        for o in orders:
            if o.is_open and o.side == "buy" and o.submitted_at and self.now() - o.submitted_at > limit:
                self.broker.cancel(o.id)
                self.note(f"Cancelled unfilled buy for {o.symbol}")

    def protect(self):
        """Every position must have a stop resting at the broker."""
        orders, positions = self.reconcile()
        buying = {o.symbol for o in orders if o.is_open and o.side == "buy"}
        for p in positions:
            if p.symbol in buying:
                continue  # entry still filling; it is cancelled after a few minutes, then covered here
            try:
                self._protect_one(p, orders)
            except Exception as error:  # retried next cycle
                self.note(f"Could not protect {p.symbol}: {type(error).__name__}", "ERROR")

    def _protect_one(self, p, orders):
        saved = self.db.position(p.symbol)
        if not saved:
            stop = round(p.entry * (1 - self.cfg.risk["max_stop_pct"]), 2)
            target = round(p.entry * (1 + self.cfg.risk["max_stop_pct"] * self.cfg.risk["take_profit_r"]), 2)
            saved = {"symbol": p.symbol, "strategy": "", "stop": stop, "target": target, "highest": p.price}
            self.db.save_position(p.symbol, "", stop, target, p.price)
            self.note(f"Adopted unknown position {p.symbol}; default stop {stop}", "WARNING")
        sells = [o for o in orders if o.symbol == p.symbol and o.is_open and o.side == "sell"]
        covered = sum(o.qty - o.filled_qty for o in sells if o.stop_price > 0)
        if p.price >= saved["target"] and not any(o.limit_price > 0 for o in sells):
            self.broker.close(p.symbol)
            self.note(f"Take profit reached: selling {p.symbol}")
        elif covered + 1e-9 < int(p.qty):
            if p.price <= saved["stop"]:
                self.broker.close(p.symbol)
                self.note(f"{p.symbol} is below its stop with no stop order: selling", "WARNING")
                return
            for o in sells:
                self.broker.cancel(o.id)
            client_id = f"stop-{p.symbol}-{self.now():%Y%m%d%H%M%S}"
            self.broker.sell_stop(p.symbol, int(p.qty), saved["stop"], client_id)
            self.note(f"Placed protective stop for {p.symbol} at {saved['stop']}")
        if p.qty != int(p.qty):
            self.note(f"{p.symbol}: fractional shares are not covered by the stop", "WARNING")

    # ---- daily decisions ----
    def manage(self, session, bars):
        """Once a day: strategy exits and trailing stops, using completed bars."""
        orders, positions = self.broker.orders(), self.broker.positions()
        approved = dict(validation.approved_strategies(self.cfg, self.now()))
        for p in positions:
            df, saved = bars.get(p.symbol), self.db.position(p.symbol)
            if df is None or not saved or df.index[-1].date() != session.previous:
                self.note(f"No fresh data for {p.symbol}; keeping existing stop", "WARNING")
                continue
            name = saved["strategy"]
            if name in STRATEGIES:
                saved_params = self.db.get(f"params:{p.symbol}") or approved.get(name)
                if STRATEGIES[name].signals(df, saved_params)["exit"].iloc[-1]:
                    self.broker.close(p.symbol)
                    self.note(f"{name} exit signal: selling {p.symbol}")
                    continue
            highest = max(saved["highest"], float(df["close"].iloc[-1]))
            stop = risk.trailing_stop(saved["stop"], highest, float(ta.atr(df).iloc[-1]), self.cfg.risk)
            if stop > saved["stop"] and stop < p.price:
                for o in orders:
                    if o.symbol == p.symbol and o.is_open and o.side == "sell" and o.stop_price > 0:
                        self.broker.raise_stop(o.id, stop)
                        self.note(f"Raised stop for {p.symbol} to {stop}")
                        break
                else:
                    stop = saved["stop"]
            else:
                stop = saved["stop"]
            self.db.save_position(p.symbol, name, stop, saved["target"], highest)

    def signals(self, bars):
        """Current entry signals from approved strategies that suit the market regime."""
        bench = bars[self.cfg.universe["benchmark"]]
        market = regime.classify(bench, self.cfg.filters["max_market_vol"]).iloc[-1]
        found = {}
        for name, params in validation.approved_strategies(self.cfg, self.now()):
            if market not in STRATEGIES[name].regimes:
                continue
            for sym, df in bars.items():
                if sym not in found and STRATEGIES[name].signals(df, params)["entry"].iloc[-1]:
                    found[sym] = (name, params)
        return market, found

    def enter(self, session, bars):
        cfg, limits = self.cfg, self.cfg.risk
        bench = bars.get(cfg.universe["benchmark"])
        if bench is None or bench.index[-1].date() != session.previous:
            self.note("Benchmark data is stale or missing: no trades", "WARNING")
            return False  # try again later in the window
        bars = {s: d for s, d in bars.items() if d.index[-1].date() == session.previous}
        market, found = self.signals(bars)
        if not found:
            self.note(f"No trade today (market: {market}, no qualifying signal)")
            return True

        account, positions, orders = self.broker.account(), self.broker.positions(), self.broker.orders()
        pending = [o for o in orders if o.is_open and o.side == "buy"]
        taken = {p.symbol for p in positions} | {o.symbol for o in pending}
        exposure = sum(abs(p.market_value) for p in positions)
        reserved = sum((o.qty - o.filled_qty) * o.limit_price for o in pending)
        exposure, cash, count = exposure + reserved, account.cash - reserved, len(taken)
        used_ids = {o.client_order_id for o in orders}
        quotes = self.data.quotes(list(found))
        ranked = scanner.scan({s: bars[s] for s in found}, cfg.filters, quotes)
        ranked = ranked.sort_values("momentum_20d", ascending=False)  # same order as the backtest

        for row in ranked.to_dict("records"):
            sym = row["symbol"]
            client_id = f"bot-{session.today:%Y%m%d}-{sym}-buy"  # one buy per symbol per day
            if count >= limits["max_positions"]:
                break
            if sym in taken or client_id in used_ids or not row["eligible"]:
                continue
            quote = quotes.get(sym)
            if quote is None or not -5 <= quote.age_seconds(self.now()) <= cfg.filters["max_quote_age_seconds"]:
                self.note(f"{sym}: quote is stale or missing, skipped", "WARNING")
                continue
            close = float(bars[sym]["close"].iloc[-1])
            ceiling = close * (1 + cfg.filters["max_chase_pct"])
            if quote.ask <= 0 or quote.ask > ceiling:
                self.note(f"{sym}: price ran past the signal, skipped")
                continue
            limit = round(min(quote.ask * 1.001, ceiling), 2)
            levels = risk.stop_and_target(limit, float(ta.atr(bars[sym]).iloc[-1]), limits)
            if not levels:
                continue
            qty = risk.position_size(account.equity, cash, exposure, limit, levels[0], limits)
            if qty < 1:
                self.note(f"{sym}: risk limits allow less than 1 share, skipped")
                continue
            if self.db.get("halted") or not self.db.get("enabled", False):
                return True  # the user pressed stop/kill while we were working
            name, params = found[sym]
            self.db.save_position(sym, name, levels[0], levels[1], limit)
            self.db.set(f"params:{sym}", params)
            order = self.broker.buy_bracket(sym, qty, limit, levels[0], levels[1], client_id)
            self.db.upsert_order(order)
            self.note(f"BUY {qty} {sym} limit {limit} stop {levels[0]} target {levels[1]} ({name})")
            exposure, cash, count = exposure + qty * limit, cash - qty * limit, count + 1
        return True

    # ---- one cycle ----
    def cycle(self):
        self.db.set("heartbeat", self.now().isoformat())
        session = self.broker.session()
        account = self.broker.account()
        positions = self.broker.positions()
        self.db.record_equity(account.equity, account.cash, sum(abs(p.market_value) for p in positions))

        if self.db.get("liquidate"):
            self._liquidate()
            self.reconcile()
            return "halted"

        peak = max(self.db.get("peak_equity", account.equity), account.equity)
        self.db.set("peak_equity", peak)
        status = risk.account_status(account.equity, account.previous_equity, peak, self.cfg.risk)
        if status == "emergency" and not self.db.get("halted"):
            self.emergency("maximum drawdown reached")
            return "halted"
        if status == "daily_halt" and self.db.get("daily_halt") != str(session.today):
            self.db.set("daily_halt", str(session.today))
            self.note("Daily loss limit reached: no new buys today", "WARNING")
            for o in self.broker.orders():
                if o.is_open and o.side == "buy":
                    self.broker.cancel(o.id)
        if not session.is_open:
            self.reconcile()
            return "closed"

        self.cancel_stale_entries(self.broker.orders())
        self.protect()
        if self.db.get("halted"):
            return "halted"

        today = str(session.today)
        first, last = self.cfg.engine["entry_window_minutes"]
        need_manage = self.db.get("managed_on") != today and session.minutes_since_open >= first
        can_enter = (self.db.get("enabled", False) and self.live_authorised() and not account.blocked
                     and self.db.get("daily_halt") != today and self.db.get("entered_on") != today
                     and first <= session.minutes_since_open <= last)
        if need_manage or can_enter:
            symbols = set(self.cfg.universe["symbols"]) | {p.symbol for p in positions}
            bars = self.data.history(sorted(symbols), self.cfg.engine["history_days"])
            if need_manage:
                self.manage(session, bars)
                self.db.set("managed_on", today)
            if can_enter and self.enter(session, {s: bars[s] for s in self.cfg.universe["symbols"] if s in bars}):
                self.db.set("entered_on", today)
        return "open"

    def run(self, sleep=time.sleep, max_cycles=None):
        """Keeps going through outages: errors are logged and retried with a growing pause."""
        self.note(f"Engine started ({'PAPER' if self.cfg.paper else 'LIVE'})")
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            try:
                self.cycle()
                self.errors = 0
            except Exception as error:
                self.errors += 1
                log.exception("Cycle failed")
                self.db.event("ERROR", f"{type(error).__name__}: {str(error)[:200]}")
            sleep(min(self.cfg.engine["poll_seconds"] * 2 ** min(self.errors, 3), 300))
