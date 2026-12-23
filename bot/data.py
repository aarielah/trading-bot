"""Market data: Alpaca, CSV files, or synthetic data for offline demos and tests."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .retry import with_retry

NY = ZoneInfo("America/New_York")
COLUMNS = ["open", "high", "low", "close", "volume"]


@dataclass
class Quote:
    bid: float
    ask: float
    time: datetime

    @property
    def spread_bps(self):
        if self.bid <= 0 or self.ask < self.bid:
            return None
        return (self.ask - self.bid) / ((self.ask + self.bid) / 2) * 10_000

    def age_seconds(self, now=None):
        return ((now or datetime.now(timezone.utc)) - self.time).total_seconds()


def synthetic_data(symbols, days=1800, seed=7):
    """Random prices. Useful to check the software works; says NOTHING about real profitability."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2018-01-02", periods=days)
    market = rng.normal(0.0003, 0.008, days)
    out = {}
    for i, sym in enumerate(symbols):
        returns = market * rng.uniform(0.7, 1.3) + rng.normal(0, 0.007, days) * (i > 0)
        close = 100 * np.exp(np.cumsum(returns))
        opens = np.r_[100, close[:-1]] * (1 + rng.normal(0, 0.003, days))
        high = np.maximum(opens, close) * (1 + rng.uniform(0, 0.01, days))
        low = np.minimum(opens, close) * (1 - rng.uniform(0, 0.01, days))
        out[sym] = pd.DataFrame({"open": opens, "high": high, "low": low, "close": close,
                                 "volume": rng.lognormal(14.5, 0.4, days)}, index=dates)
    return out


def load_csv_dir(folder):
    """One file per symbol: SPY.csv with columns date,open,high,low,close,volume (split-adjusted)."""
    out = {}
    for file in sorted(Path(folder).glob("*.csv")):
        df = pd.read_csv(file, parse_dates=["date"]).set_index("date").sort_index()
        df = df[COLUMNS].dropna()
        if df.index.duplicated().any() or (df[["open", "high", "low", "close"]] <= 0).any().any():
            raise ValueError(f"{file.name}: duplicate dates or non-positive prices")
        out[file.stem.upper()] = df
    return out


class AlpacaData:
    def __init__(self, cfg):
        from alpaca.data.historical import StockHistoricalDataClient
        self.cfg = cfg
        self.client = StockHistoricalDataClient(cfg.api_key, cfg.secret_key)

    def history(self, symbols, days):
        """Completed daily bars only (today's unfinished bar is excluded)."""
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame
        midnight = datetime.now(NY).replace(hour=0, minute=0, second=0, microsecond=0)
        request = StockBarsRequest(
            symbol_or_symbols=list(symbols), timeframe=TimeFrame.Day,
            start=midnight - timedelta(days=days), end=midnight - timedelta(seconds=1),
            adjustment=Adjustment.ALL, feed=DataFeed(self.cfg.engine["history_feed"]))
        raw = with_retry(self.client.get_stock_bars, request).df
        out = {}
        if raw.empty:
            return out
        for sym in raw.index.get_level_values("symbol").unique():
            df = raw.xs(sym, level="symbol")[COLUMNS].copy()
            df.index = df.index.tz_convert(NY).normalize().tz_localize(None)
            out[sym] = df
        return out

    def quotes(self, symbols):
        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockLatestQuoteRequest
        request = StockLatestQuoteRequest(symbol_or_symbols=list(symbols),
                                          feed=DataFeed(self.cfg.engine["quote_feed"]))
        raw = with_retry(self.client.get_stock_latest_quote, request)
        return {s: Quote(float(q.bid_price), float(q.ask_price), q.timestamp) for s, q in raw.items()}
