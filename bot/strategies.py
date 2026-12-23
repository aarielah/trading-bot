"""Seven long-only strategies. Each returns two True/False series: `entry` and `exit`.

`regimes` lists the market conditions in which a strategy is allowed to open trades.
`grid` is deliberately tiny: the more settings you try, the easier it is to fool yourself.
"""
from dataclasses import dataclass, field

import pandas as pd

from . import indicators as ta


def _crossed_above(a, b):
    return (a > b) & (a.shift() <= b.shift())


def _crossed_below(a, b):
    return (a < b) & (a.shift() >= b.shift())


def _macd_ok(close, required):
    if not required:
        return pd.Series(True, index=close.index)
    line, sig = ta.macd(close)
    return line > sig


def momentum(df, lookback=60, threshold=0.05, macd_confirm=True):
    c = df["close"]
    change = c.pct_change(lookback)
    entry = (change > threshold) & (c > ta.sma(c, 50)) & _macd_ok(c, macd_confirm)
    return entry, change < 0


def ma_crossover(df, fast=20, slow=50):
    f, s = ta.sma(df["close"], fast), ta.sma(df["close"], slow)
    return _crossed_above(f, s), _crossed_below(f, s)


def rsi_reversal(df, period=14, low=30, high=70):
    r = ta.rsi(df["close"], period)
    level = pd.Series(low, index=r.index)
    return _crossed_above(r, level), r > high


def macd_trend(df, trend=100):
    c = df["close"]
    line, sig = ta.macd(c)
    return _crossed_above(line, sig) & (c > ta.sma(c, trend)), _crossed_below(line, sig)


def volume_breakout(df, lookback=20, volume_mult=1.5, macd_confirm=False):
    c = df["close"]
    prior_high = df["high"].rolling(lookback).max().shift()  # excludes today
    prior_volume = df["volume"].rolling(20).mean().shift()
    entry = (c > prior_high) & (df["volume"] > volume_mult * prior_volume) & _macd_ok(c, macd_confirm)
    return entry, c < df["low"].rolling(10).min().shift()


def vwap_trend(df, window=20, buffer=0.01):
    c = df["close"]
    v = ta.rolling_vwap(df, window)
    return _crossed_above(c, v) & (v > v.shift(5)), c < v * (1 - buffer)


def mean_reversion(df, window=20, entry_z=-2.0):
    c = df["close"]
    z = ta.zscore(c, window)
    return (z < entry_z) & (c > ta.sma(c, 200)), z > 0


@dataclass(frozen=True)
class Strategy:
    name: str
    func: object
    regimes: tuple
    grid: tuple = field(default_factory=tuple)

    def signals(self, df, params=None):
        entry, exit_ = self.func(df, **(params or self.grid[0]))
        return pd.DataFrame({"entry": entry.fillna(False).astype(bool),
                             "exit": exit_.fillna(False).astype(bool)}, index=df.index)


STRATEGIES = {s.name: s for s in [
    Strategy("momentum", momentum, ("trend",),
             ({"lookback": 60, "threshold": 0.05}, {"lookback": 120, "threshold": 0.08})),
    Strategy("ma_crossover", ma_crossover, ("trend",),
             ({"fast": 20, "slow": 50}, {"fast": 50, "slow": 200})),
    Strategy("rsi", rsi_reversal, ("range", "trend"),
             ({"period": 14, "low": 30, "high": 70}, {"period": 14, "low": 35, "high": 65})),
    Strategy("macd", macd_trend, ("trend",), ({"trend": 100}, {"trend": 200})),
    Strategy("volume_breakout", volume_breakout, ("trend", "range"),
             ({"lookback": 20, "volume_mult": 1.5}, {"lookback": 50, "volume_mult": 1.3, "macd_confirm": True})),
    Strategy("vwap", vwap_trend, ("trend", "range"),
             ({"window": 20, "buffer": 0.01}, {"window": 50, "buffer": 0.02})),
    Strategy("mean_reversion", mean_reversion, ("range", "trend"),
             ({"window": 20, "entry_z": -2.0}, {"window": 10, "entry_z": -1.8})),
]}
