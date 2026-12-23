"""Performance statistics for an equity curve and a list of closed trades."""
import numpy as np


def max_drawdown(equity, initial=None):
    peak = equity.cummax()
    if initial is not None:
        peak = peak.clip(lower=initial)
    return float((1 - equity / peak).max()) if len(equity) else 0.0


def compute(equity, trades, initial, benchmark=None):
    """`trades` is a list of dicts with a net 'pnl' and 'costs'. Sharpe/Sortino assume 0% cash yield."""
    values = np.concatenate([[initial], equity.to_numpy(dtype=float)])
    returns = values[1:] / values[:-1] - 1
    pnl = np.array([t["pnl"] for t in trades], dtype=float)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    std = returns.std(ddof=1) if len(returns) > 1 else 0.0
    downside = np.sqrt(np.mean(np.minimum(returns, 0) ** 2)) if len(returns) else 0.0
    out = {
        "total_return": float(values[-1] / initial - 1),
        "net_profit": float(values[-1] - initial),
        "trading_costs": float(sum(t.get("costs", 0) for t in trades)),
        "trades": len(pnl),
        "win_rate": float(len(wins) / len(pnl)) if len(pnl) else 0.0,
        "sharpe": float(returns.mean() / std * np.sqrt(252)) if std > 0 else 0.0,
        "sortino": float(returns.mean() / downside * np.sqrt(252)) if downside > 0 else 0.0,
        "max_drawdown": max_drawdown(equity, initial),
        "profit_factor": float(wins.sum() / -losses.sum()) if len(losses) else (999.0 if len(wins) else 0.0),
        "avg_win": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss": float(losses.mean()) if len(losses) else 0.0,
        "avg_trade": float(pnl.mean()) if len(pnl) else 0.0,
        "volatility": float(std * np.sqrt(252)),
    }
    if benchmark is not None and len(equity):
        b = benchmark.reindex(equity.index).ffill().dropna()
        if len(b) > 1:
            out["benchmark_return"] = float(b.iloc[-1] / b.iloc[0] - 1)
            out["benchmark_max_drawdown"] = max_drawdown(b)
            out["excess_return"] = out["total_return"] - out["benchmark_return"]
    return out
