"""Event-by-event daily backtester.

Order of events on each bar:
  1. at the OPEN, fill orders decided on an EARLIER bar
  2. during the bar, check stops and targets (stop is assumed first if both were touched)
  3. at the CLOSE, value the account and decide what to do next
"""
from dataclasses import dataclass

import pandas as pd

from . import indicators as ta
from . import metrics, regime, risk
from .strategies import STRATEGIES


@dataclass
class Result:
    equity: pd.Series
    trades: list
    metrics: dict
    halted: bool = False


def prepare(data, strategy, params):
    """Signals are computed once on all history. This is safe: every indicator only looks back."""
    frames = {}
    for sym, df in data.items():
        f = df[["open", "high", "low", "close", "volume"]].copy()
        f[["entry", "exit"]] = strategy.signals(df, params)
        f["atr"] = ta.atr(df)
        f["rank"] = df["close"].pct_change(20)
        frames[sym] = f
    return frames


def run_backtest(data, benchmark, strategy_name, cfg, params=None, start=None, end=None,
                 initial=10_000.0):
    strategy = STRATEGIES[strategy_name]
    frames = prepare(data, strategy, params)
    regimes = regime.classify(benchmark, cfg.filters["max_market_vol"])
    dates = benchmark.index
    if start is not None:
        dates = dates[dates >= start]
    if end is not None:
        dates = dates[dates <= end]
    rows = {s: f.to_dict("index") for s, f in frames.items()}

    costs, limits = cfg.costs, cfg.risk
    friction = (costs["slippage_bps"] + costs["half_spread_bps"]) / 10_000
    delay = costs["execution_delay_bars"]

    cash, previous, peak = initial, initial, initial
    positions, buys, sells = {}, {}, {}
    trades, curve, halted = [], [], False

    def close_position(sym, raw_price, date, reason):
        nonlocal cash
        p = positions.pop(sym)
        price = raw_price * (1 - friction)
        fee = p["qty"] * (price * costs["sell_fee_bps"] / 10_000 + costs["commission_per_share"])
        cash += p["qty"] * price - fee
        total_costs = p["entry_cost"] + fee + p["qty"] * raw_price * friction
        pnl = p["qty"] * (price - p["entry"]) - fee - p["entry_fee"]
        trades.append({"symbol": sym, "entry_date": p["date"], "exit_date": date, "qty": p["qty"],
                       "entry": p["entry"], "exit": price, "pnl": pnl, "costs": total_costs,
                       "r": pnl / (p["qty"] * p["initial_risk"]), "reason": reason})
        sells.pop(sym, None)

    for i, date in enumerate(dates):
        today = {s: r[date] for s, r in rows.items() if date in r}

        # 1. open: sells first so their cash is available
        for sym in [s for s, due in sells.items() if due[0] <= i and s in today]:
            close_position(sym, today[sym]["open"], date, sells[sym][1])
        for sym in [s for s, o in buys.items() if o["due"] <= i]:
            order = buys.pop(sym)
            bar = today.get(sym)
            if bar is None or sym in positions or halted or len(positions) >= limits["max_positions"]:
                continue
            raw = bar["open"]
            if raw > order["close"] * (1 + cfg.filters["max_chase_pct"]):
                continue  # ran away from the signal price
            price = raw * (1 + friction)
            levels = risk.stop_and_target(price, order["atr"], limits)
            if not levels:
                continue
            exposure = sum(p["qty"] * p["last"] for p in positions.values())
            qty = risk.position_size(previous, cash, exposure, price, levels[0], limits)
            fee = qty * costs["commission_per_share"]
            if qty < 1 or qty * price + fee > cash:
                continue
            cash -= qty * price + fee
            positions[sym] = {"qty": qty, "entry": price, "stop": levels[0], "target": levels[1],
                              "high": price, "last": price, "date": date, "entry_fee": fee,
                              "entry_cost": fee + qty * raw * friction,
                              "initial_risk": price - levels[0]}

        # 2. intrabar stops and targets (gaps fill at the open, which can be worse than the stop)
        for sym in list(positions):
            bar, p = today.get(sym), positions.get(sym)
            if bar is None:
                continue
            if bar["low"] <= p["stop"]:
                close_position(sym, min(bar["open"], p["stop"]), date, "stop")
            elif bar["high"] >= p["target"]:
                close_position(sym, max(bar["open"], p["target"]), date, "target")

        # 3. close: value, then decide
        for sym, p in positions.items():
            if sym in today:
                bar = today[sym]
                p["last"] = bar["close"]
                p["high"] = max(p["high"], bar["close"])
                p["stop"] = risk.trailing_stop(p["stop"], p["high"], bar["atr"], limits)
                if bar["exit"] and sym not in sells:
                    sells[sym] = (i + delay, "signal")
        equity = cash + sum(p["qty"] * p["last"] for p in positions.values())
        curve.append(equity)
        peak = max(peak, equity)
        status = risk.account_status(equity, previous, peak, limits)
        previous = equity
        if status == "emergency" and not halted:
            halted = True
            buys.clear()
            sells = {s: (i + 1, "emergency") for s in positions}
        if halted or status != "ok" or regimes.get(date) not in strategy.regimes:
            continue
        candidates = [(s, b) for s, b in today.items()
                      if b["entry"] and s not in positions and s not in buys]
        for sym, bar in sorted(candidates, key=lambda x: -x[1]["rank"] if x[1]["rank"] == x[1]["rank"] else 0):
            buys[sym] = {"due": i + delay, "close": bar["close"], "atr": bar["atr"]}

    if len(dates):  # close whatever is still open, paying costs
        for sym in list(positions):
            close_position(sym, positions[sym]["last"], dates[-1], "end of test")
        curve[-1] = cash
    equity = pd.Series(curve, index=dates, dtype=float)
    stats = metrics.compute(equity, trades, initial, benchmark["close"])
    return Result(equity, trades, stats, halted)
