"""Ranks symbols with a transparent 0-100 score.

The score is a sorting aid made of hand-chosen weights. It is NOT a probability of profit.
"""
import numpy as np
import pandas as pd

from . import indicators as ta

WEIGHTS = {"volume": 25, "momentum": 25, "technicals": 20, "liquidity": 15, "volatility": 15}


def _clip01(x):
    return float(np.clip(np.nan_to_num(x), 0, 1))


def score_symbol(df, filters, quote=None):
    c = df["close"]
    price = float(c.iloc[-1])
    avg_volume = df["volume"].rolling(20).mean().shift().iloc[-1]
    rel_volume = float(df["volume"].iloc[-1] / avg_volume) if avg_volume > 0 else 0.0
    momentum = float(c.pct_change(20).iloc[-1])
    vol = float(ta.annual_vol(c).iloc[-1])
    dollar_volume = float((c * df["volume"]).rolling(20).mean().iloc[-1])
    line, sig = ta.macd(c)
    rsi = float(ta.rsi(c).iloc[-1])

    technicals = (0.5 * (price > ta.sma(c, 50).iloc[-1])
                  + 0.25 * (line.iloc[-1] > sig.iloc[-1]) + 0.25 * (40 <= rsi <= 70))
    volatility = 1.0 if 0.10 <= vol <= 0.35 else (vol / 0.10 if vol < 0.10 else 1 - (vol - 0.35) / 0.35)
    parts = {
        "volume": _clip01((rel_volume - 0.8) / 1.7),
        "momentum": _clip01(momentum / 0.10),
        "technicals": _clip01(technicals),
        "liquidity": _clip01(np.log10(max(dollar_volume, 1) / 1e6) / 3),
        "volatility": _clip01(volatility),
    }
    points = {k: round(v * WEIGHTS[k], 1) for k, v in parts.items()}

    spread = quote.spread_bps if quote else None
    problems = []
    if not np.isfinite(dollar_volume) or dollar_volume < filters["min_avg_dollar_volume"]:
        problems.append("illiquid")
    if price < filters["min_price"]:
        problems.append("price too low")
    if quote and (spread is None or spread > filters["max_spread_bps"]):
        problems.append("spread too wide")
    return {"price": price, "rel_volume": rel_volume, "momentum_20d": momentum, "volatility": vol,
            "dollar_volume": dollar_volume, "rsi": rsi, "spread_bps": spread,
            "score": round(sum(points.values()), 1),
            **{f"pts_{k}": v for k, v in points.items()},
            "eligible": not problems, "problems": ", ".join(problems)}


def scan(bars, filters, quotes=None):
    rows = [{"symbol": sym, **score_symbol(df, filters, (quotes or {}).get(sym))}
            for sym, df in bars.items() if len(df) >= 60]
    if not rows:
        return pd.DataFrame(columns=["symbol", "score", "eligible"])
    return pd.DataFrame(rows).sort_values(["eligible", "score"], ascending=False).reset_index(drop=True)
