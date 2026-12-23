"""Technical indicators. Every value uses only the current and earlier bars (no look-ahead)."""
import numpy as np
import pandas as pd


def sma(s, n):
    return s.rolling(n).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close, n=14):
    """Wilder's RSI, 0-100."""
    change = close.diff()
    gain = change.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-change.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    out = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    out = out.mask((loss == 0) & (gain > 0), 100.0)
    return out.mask((loss == 0) & (gain == 0), 50.0)


def macd(close, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig


def atr(df, n=14):
    """Average True Range: the typical size of one bar's price movement."""
    prev = df["close"].shift()
    true_range = pd.concat(
        [df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1
    ).max(axis=1)
    return true_range.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rolling_vwap(df, n=20):
    """Volume-weighted average price over the last n bars (daily data, so not intraday VWAP)."""
    typical = (df["high"] + df["low"] + df["close"]) / 3
    return (typical * df["volume"]).rolling(n).sum() / df["volume"].rolling(n).sum()


def zscore(s, n=20):
    return (s - s.rolling(n).mean()) / s.rolling(n).std().replace(0, np.nan)


def annual_vol(close, n=20):
    return close.pct_change().rolling(n).std() * np.sqrt(252)
