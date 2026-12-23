"""Capital growth calculator and Monte Carlo simulation.

Results are only as good as the assumed trade outcomes. They are scenarios, not forecasts.
"""
import numpy as np


def required_returns(start, target, months):
    if start <= 0 or target <= 0 or months <= 0:
        raise ValueError("start, target and months must be positive")
    growth = target / start
    return {"total": growth - 1, "monthly": growth ** (1 / months) - 1, "annual": growth ** (12 / months) - 1}


def monte_carlo(start, target, months, max_loss_pct, risk_per_trade, trades_per_month=6,
                win_rate=0.40, avg_win_r=1.6, avg_loss_r=1.0, cost_r=0.03, r_multiples=None,
                sims=5000, seed=1):
    """One 'R' is the amount risked on a trade. Trading stops once the max loss is hit."""
    if not (0 < risk_per_trade <= 0.05 and 0 < max_loss_pct < 1 and 0 <= win_rate <= 1):
        raise ValueError("check risk_per_trade, max_loss_pct and win_rate")
    required_returns(start, target, months)
    n = max(1, int(round(months * trades_per_month)))
    rng = np.random.default_rng(seed)
    if r_multiples is not None and len(r_multiples):
        outcomes = rng.choice(np.asarray(r_multiples, dtype=float), size=(sims, n))  # already net of costs
    else:
        outcomes = np.where(rng.random((sims, n)) < win_rate, avg_win_r, -avg_loss_r) - cost_r

    paths = np.empty((sims, n + 1))
    paths[:, 0] = start
    stopped = np.zeros(sims, dtype=bool)
    floor = start * (1 - max_loss_pct)
    for i in range(n):
        step = paths[:, i] * np.maximum(1 + risk_per_trade * outcomes[:, i], 0)
        paths[:, i + 1] = np.where(stopped, paths[:, i], step)
        stopped |= paths[:, i + 1] <= floor
    final = paths[:, -1]
    peaks = np.maximum.accumulate(paths, axis=1)
    return {
        "p_lose_money": float(np.mean(final < start)),
        "p_hit_max_loss": float(np.mean(stopped)),
        "p_reach_target": float(np.mean(paths.max(axis=1) >= target)),
        "p_end_above_target": float(np.mean(final >= target)),
        "percentiles": {p: float(np.percentile(final, p)) for p in (5, 25, 50, 75, 95)},
        "median_max_drawdown": float(np.median((1 - paths / peaks).max(axis=1))),
        "bands": {p: np.percentile(paths, p, axis=0) for p in (5, 50, 95)},
        "trades": n,
    }
