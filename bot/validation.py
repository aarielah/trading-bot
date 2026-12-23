"""Walk-forward validation: choose settings on the past, score them on the following unseen period."""
import json
from datetime import datetime, timezone

import pandas as pd

from . import metrics
from .backtest import run_backtest
from .strategies import STRATEGIES

INITIAL = 100_000.0  # large enough that whole-share rounding does not distort results


def choose_params(data, bench, name, cfg, start, end):
    """Best setting on TRAINING data only. Returns None (stay in cash) if nothing worked."""
    best = None
    for params in STRATEGIES[name].grid:
        m = run_backtest(data, bench, name, cfg, params, start, end, INITIAL).metrics
        if m["trades"] >= 8 and m["net_profit"] > 0 and m["profit_factor"] > 1.05:
            if best is None or m["sharpe"] > best[0]:
                best = (m["sharpe"], params)
    return best[1] if best else None


def walk_forward(data, bench, name, cfg):
    v = cfg.validation
    dates = bench.index
    split = int(len(dates) * (1 - v["holdout_fraction"]))
    warmup = 200
    if split < warmup + v["train_days"] + v["test_days"]:
        raise ValueError("Not enough history: need roughly 6 years of daily bars or smaller windows")

    equity, trades, pieces, level, folds = INITIAL, [], [], INITIAL, []
    start = warmup
    while start + v["train_days"] + v["test_days"] <= split:
        train_end = start + v["train_days"] - 1
        test_start, test_end = train_end + 1, train_end + v["test_days"]
        params = choose_params(data, bench, name, cfg, dates[start], dates[train_end])
        if params is None:
            piece = pd.Series(level, index=dates[test_start:test_end + 1])
        else:
            res = run_backtest(data, bench, name, cfg, params, dates[test_start], dates[test_end], INITIAL)
            scale = level / INITIAL
            piece = res.equity * scale
            trades += [{**t, "pnl": t["pnl"] * scale, "costs": t["costs"] * scale} for t in res.trades]
        level = float(piece.iloc[-1])
        pieces.append(piece)
        folds.append({"train_end": str(dates[train_end].date()), "test_end": str(dates[test_end].date()),
                      "params": params})
        start += v["test_days"]

    oos = pd.concat(pieces)
    out_of_sample = metrics.compute(oos, trades, equity, bench["close"])

    # Settings for the future come from the newest development window.
    params = choose_params(data, bench, name, cfg, dates[split - v["train_days"]], dates[split - 1])
    holdout = None
    if params is not None:
        holdout = run_backtest(data, bench, name, cfg, params, dates[split], dates[-1], INITIAL).metrics

    reasons = []
    if params is None:
        reasons.append("no profitable setting in the latest training window")
    if out_of_sample["trades"] < v["min_trades"]:
        reasons.append(f"only {out_of_sample['trades']} out-of-sample trades")
    if out_of_sample["net_profit"] <= 0:
        reasons.append("lost money out of sample")
    if out_of_sample["profit_factor"] < v["min_profit_factor"]:
        reasons.append("profit factor too low")
    if out_of_sample["sharpe"] < v["min_sharpe"]:
        reasons.append("Sharpe ratio too low")
    if out_of_sample["max_drawdown"] > v["max_drawdown"]:
        reasons.append("drawdown too large")
    return {"approved": not reasons, "reasons": reasons, "params": params,
            "out_of_sample": out_of_sample, "holdout": holdout, "folds": folds,
            "r_multiples": [round(t["r"], 3) for t in trades]}


def validate_all(data, bench, cfg, source):
    results = {name: walk_forward(data, bench, name, cfg) for name in STRATEGIES}
    report = {"generated": datetime.now(timezone.utc).isoformat(), "source": source,
              "symbols": sorted(data), "strategies": results}
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.validated_path.write_text(json.dumps(report, indent=2, default=str))
    return report


def approved_strategies(cfg, now=None):
    """[(name, params)] the live engine may use. Empty list means NO TRADE."""
    try:
        report = json.loads(cfg.validated_path.read_text())
        age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(report["generated"])
    except (OSError, ValueError, KeyError):
        return []
    if report.get("source") != "alpaca" or age.days > cfg.validation["max_age_days"]:
        return []  # synthetic/CSV or old results never authorise orders
    if not set(cfg.universe["symbols"]) <= set(report.get("symbols", [])):
        return []  # the universe changed since validation
    good = [(n, r) for n, r in report["strategies"].items() if r["approved"] and n in STRATEGIES]
    good.sort(key=lambda x: -x[1]["out_of_sample"]["sharpe"])
    return [(n, r["params"]) for n, r in good]
