import numpy as np
import pandas as pd
import pytest

from bot import indicators as ta
from bot import metrics, regime, risk, scanner, simulator
from bot.backtest import run_backtest
from bot.config import check
from bot.strategies import STRATEGIES, Strategy
from bot.validation import approved_strategies, validate_all


@pytest.mark.parametrize("name", list(STRATEGIES))
def test_strategy_has_no_lookahead(name, bars):
    """Signals on a shortened history must equal signals computed with the future available."""
    strategy = STRATEGIES[name]
    for params in strategy.grid:
        full = strategy.signals(bars["SPY"], params)
        for cut in (300, 451, 600):
            pd.testing.assert_frame_equal(strategy.signals(bars["SPY"].iloc[:cut], params), full.iloc[:cut])


def test_regime_has_no_lookahead(bars):
    pd.testing.assert_series_equal(regime.classify(bars["SPY"].iloc[:500]),
                                   regime.classify(bars["SPY"]).iloc[:500])


def test_rsi_range_and_rising_prices():
    up = pd.Series(np.arange(1.0, 60.0))
    assert ta.rsi(up).iloc[-1] == 100
    assert ta.rsi(up[::-1].reset_index(drop=True)).iloc[-1] == 0


def test_position_size_respects_every_limit(cfg):
    r = cfg.risk
    assert risk.position_size(10_000, 10_000, 0, 100, 95, r) == 10     # 0.5% = $50 / $5
    assert risk.position_size(10_000, 10_000, 0, 100, 99.9, r) == 20   # 20% position cap
    assert risk.position_size(10_000, 300, 0, 100, 95, r) == 3         # cash, no borrowing
    assert risk.position_size(10_000, 10_000, 7_900, 100, 95, r) == 1  # exposure cap
    assert risk.position_size(10_000, 10_000, 0, 100, 100, r) == 0


def test_account_limits_and_trailing_stop(cfg):
    assert risk.account_status(100, 100, 100, cfg.risk) == "ok"
    assert risk.account_status(97.9, 100, 100, cfg.risk) == "daily_halt"
    assert risk.account_status(90, 91, 100, cfg.risk) == "emergency"
    assert risk.trailing_stop(95, 110, 2, cfg.risk) == 104
    assert risk.trailing_stop(105, 110, 2, cfg.risk) == 105  # never moves down


def test_unsafe_config_is_rejected(cfg):
    cfg.risk["max_total_exposure"] = 2.0
    with pytest.raises(ValueError):
        check(cfg)


def make_bars(rows):
    base = [(100, 101, 99, 100, 1e6)] * 210
    data = base + [(*r, 1e6) for r in rows]
    index = pd.bdate_range("2020-01-01", periods=len(data))
    return pd.DataFrame(data, columns=["open", "high", "low", "close", "volume"], index=index)


def test_fill_next_open_and_gap_through_stop(cfg, monkeypatch):
    def once(df):
        entry = pd.Series(False, index=df.index)
        entry.iloc[210] = True
        return entry, entry & False

    monkeypatch.setitem(STRATEGIES, "test", Strategy("test", once, ("range", "trend", "unfavorable"), ({},)))
    df = make_bars([(100, 101, 99, 100), (100.5, 101, 100, 100.5), (80, 81, 79, 80)])
    result = run_backtest({"SPY": df}, df, "test", cfg)
    trade = result.trades[0]
    assert trade["entry_date"] == df.index[211]             # signal bar 210, filled next bar
    assert trade["entry"] == pytest.approx(100.5 * 1.0008)  # slippage + half spread
    assert trade["exit"] == pytest.approx(80 * 0.9992)      # filled at the gap, not at the stop
    assert trade["r"] < -5                                  # a gap can lose far more than planned
    assert result.equity.iloc[-1] == pytest.approx(10_000 + trade["pnl"])


def test_backtest_accounting_and_costs(bars, cfg):
    result = run_backtest(bars, bars["SPY"], "vwap", cfg)
    assert result.metrics["trades"] > 0
    assert result.equity.iloc[-1] == pytest.approx(10_000 + sum(t["pnl"] for t in result.trades))
    assert result.metrics["trading_costs"] > 0


def test_metrics_known_values():
    equity = pd.Series([110.0, 99.0, 108.9])
    m = metrics.compute(equity, [{"pnl": 10}, {"pnl": -5}], 100)
    assert m["max_drawdown"] == pytest.approx(0.10)
    assert m["profit_factor"] == 2 and m["win_rate"] == 0.5


def test_validation_never_authorises_synthetic_data(bars, cfg):
    cfg.validation.update(train_days=200, test_days=100)
    report = validate_all(bars, bars["SPY"], cfg, "synthetic")
    assert set(report["strategies"]) == set(STRATEGIES)
    assert approved_strategies(cfg) == []
    for r in report["strategies"].values():
        for fold in r["folds"]:
            assert fold["train_end"] < fold["test_end"]


def test_scanner_and_simulator(bars, cfg):
    table = scanner.scan(bars, cfg.filters)
    assert table["score"].between(0, 100).all()
    assert simulator.required_returns(100, 200, 12)["annual"] == pytest.approx(1.0)
    loser = simulator.monte_carlo(1000, 2000, 24, 0.1, 0.01, win_rate=0, sims=100)
    assert loser["p_lose_money"] == 1 and loser["p_hit_max_loss"] == 1 and loser["p_reach_target"] == 0
    assert loser["percentiles"][50] > 880  # stopped near the loss limit
