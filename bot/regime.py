"""Label market conditions from the benchmark (SPY) so strategies can stand aside."""
import numpy as np
import pandas as pd

from . import indicators as ta


def classify(benchmark, max_vol=0.30):
    """Returns 'trend', 'range', 'unfavorable' or 'unknown' per bar.

    unfavorable: below the 200-day average, or very volatile -> NO TRADE
    trend:       above the average and moving fairly directly upward
    range:       above the average but choppy
    """
    c = benchmark["close"]
    s50, s200 = ta.sma(c, 50), ta.sma(c, 200)
    vol = ta.annual_vol(c)
    # efficiency ratio: net movement / total movement (1 = straight line, 0 = pure chop)
    efficiency = c.diff(20).abs() / c.diff().abs().rolling(20).sum().replace(0, np.nan)
    out = pd.Series("range", index=c.index, dtype=object)
    out[(s50 > s200) & (c.diff(20) > 0) & (efficiency >= 0.3)] = "trend"
    out[(c < s200) | (vol > max_vol)] = "unfavorable"
    out[s200.isna() | vol.isna()] = "unknown"
    return out
