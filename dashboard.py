"""Run with:  streamlit run dashboard.py"""
import json
from datetime import datetime, timezone

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from bot import data, metrics, scanner, simulator, validation
from bot.backtest import run_backtest
from bot.config import load_config
from bot.database import Database
from bot.factory import build_engine
from bot.strategies import STRATEGIES

st.set_page_config(page_title="Trading bot", layout="wide")
cfg = load_config()
demo = not cfg.has_keys
db = Database(cfg.db_path)
GAIN, LOSS, ACCENT = "#4FB286", "#E0676B", "#E8B44C"


def line_chart(series_by_name, height=320, percent=False):
    fig = go.Figure()
    for (name, series), color in zip(series_by_name.items(), [ACCENT, "#7FA7D9", GAIN, LOSS]):
        fig.add_trace(go.Scatter(x=series.index, y=series.values, name=name, line={"color": color, "width": 2}))
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=10, b=0), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", font_color="#E6EAF2", legend_orientation="h",
                      yaxis_tickformat=".0%" if percent else None)
    st.plotly_chart(fig)


@st.cache_data(ttl=900, show_spinner="Loading daily bars")
def history(days):
    if demo:
        return data.synthetic_data(cfg.universe["symbols"])
    return data.AlpacaData(cfg).history(cfg.universe["symbols"], days)


# ---------- safety status and controls ----------
halted = db.get("halted", "")
enabled = db.get("enabled", False)
beat = db.get("heartbeat")
alive = bool(beat) and (datetime.now(timezone.utc) - datetime.fromisoformat(beat)).total_seconds() < 420

st.title("Trading bot")
mode = "Demo (no API keys)" if demo else "Paper trading" if cfg.paper else "LIVE, REAL MONEY"
if halted:
    st.error(f"{mode}. Emergency halt: {halted}. No new buys until you reset it from the command line.")
elif demo:
    st.info(f"{mode}. All prices below are randomly generated. Add paper keys to .env to connect.")
elif not alive:
    st.warning(f"{mode}. The engine is not running. Start it in a terminal: python -m bot run")
elif enabled:
    st.success(f"{mode}. Engine running and allowed to buy (only validated strategies).")
else:
    st.warning(f"{mode}. Engine running, buying is stopped. Existing positions are still protected.")

with st.sidebar:
    st.header("Controls")
    if st.button("Start buying", disabled=demo or bool(halted), width="stretch"):
        db.set("enabled", True)
        st.rerun()
    if st.button("Stop buying", disabled=demo, width="stretch"):
        db.set("enabled", False)
        st.rerun()
    st.divider()
    st.subheader("Emergency kill switch")
    sure = st.checkbox("Cancel buys, sell every position and halt")
    if st.button("Kill switch", type="primary", disabled=demo or not sure, width="stretch"):
        db.set("enabled", False)  # takes effect even if the broker call below fails
        db.set("halted", "manual kill switch")
        db.set("liquidate", True)
        try:
            build_engine(cfg).emergency("manual kill switch")
            st.success("Sent. If the market is closed, selling waits for the open (engine must be running).")
        except Exception as error:
            st.error(f"Broker unreachable ({type(error).__name__}). Sell manually in the Alpaca website now.")
    if not demo and not cfg.paper:
        st.caption("Live buying also needs: python -m bot authorize-live")

overview, holdings, market, performance, planner = st.tabs(
    ["Account", "Positions and trades", "Scanner and signals", "Strategies", "Growth simulator"])


# ---------- account ----------
@st.fragment(run_every=30)
def account_panel():
    rows = db.query("SELECT * FROM equity ORDER BY ts")
    account, positions, error = None, [], None
    if not demo:
        try:
            broker = build_engine(cfg).broker
            account, positions = broker.account(), broker.positions()
        except Exception as e:
            error = type(e).__name__
    if error:
        st.error(f"Cannot reach Alpaca ({error}). Showing stored history.")
    equity = pd.Series([r["equity"] for r in rows], index=pd.to_datetime([r["ts"] for r in rows]), dtype=float)
    now = account.equity if account else (equity.iloc[-1] if len(equity) else None)
    if now is None:
        st.write("No account history yet. It appears once the engine has run.")
        return
    start = equity.iloc[0] if len(equity) else now
    exposure = sum(abs(p.market_value) for p in positions)
    a, b, c, d, e = st.columns(5)
    a.metric("Account balance", f"${now:,.2f}")
    b.metric("Today", f"${now - account.previous_equity:+,.2f}" if account else "n/a")
    c.metric("Since first record", f"${now - start:+,.2f}")
    d.metric("Invested", f"{exposure / now:.1%}" if now else "0%")
    e.metric("Max drawdown", f"{metrics.max_drawdown(equity):.2%}" if len(equity) else "0.00%")
    if len(equity):
        st.subheader("Equity")
        line_chart({"Account": equity})
        st.subheader("Drawdown from peak")
        line_chart({"Drawdown": equity / equity.cummax() - 1}, height=200, percent=True)
    st.subheader("Risk limits")
    r = cfg.risk
    st.write(f"Risk per trade {r['risk_per_trade']:.2%}, daily loss limit {r['daily_loss_limit']:.0%}, "
             f"shutdown at {r['max_drawdown']:.0%} drawdown, at most {r['max_total_exposure']:.0%} invested.")
    open_risk = 0.0
    for p in positions:
        saved = db.position(p.symbol)
        open_risk += max(0, p.price - saved["stop"]) * p.qty if saved else p.market_value
    st.write(f"Loss if every stop filled exactly: ${open_risk:,.2f}. Price gaps can make it larger.")


with overview:
    account_panel()

with holdings:
    st.subheader("Active positions")
    saved = db.query("SELECT * FROM positions")
    if not demo:
        try:
            current = build_engine(cfg).broker.positions()
            meta = {r["symbol"]: r for r in saved}
            saved = [{"symbol": p.symbol, "shares": p.qty, "entry": p.entry, "price": p.price,
                      "unrealised": (p.price - p.entry) * p.qty,
                      "stop": meta.get(p.symbol, {}).get("stop"), "target": meta.get(p.symbol, {}).get("target"),
                      "strategy": meta.get(p.symbol, {}).get("strategy")} for p in current]
        except Exception as error:
            st.error(f"Cannot reach Alpaca ({type(error).__name__}).")
    if saved:
        st.dataframe(pd.DataFrame(saved), hide_index=True)
    else:
        st.write("No open positions.")
    st.subheader("Closed trades")
    closed = db.closed_trades()
    if closed:
        st.dataframe(pd.DataFrame(closed), hide_index=True)
    else:
        st.write("No closed trades yet.")
    st.subheader("Orders")
    orders = db.query("SELECT symbol,side,type,qty,filled_qty,filled_price,status,submitted_at "
                      "FROM orders ORDER BY submitted_at DESC LIMIT 200")
    if orders:
        st.dataframe(pd.DataFrame(orders), hide_index=True)
    else:
        st.write("No orders yet.")
    with st.expander("Event log"):
        st.dataframe(pd.DataFrame(db.query("SELECT ts,level,message FROM events ORDER BY id DESC LIMIT 200")),
                     hide_index=True)

try:
    bars = history(cfg.engine["history_days"])
except Exception as error:
    bars = {}
    st.error(f"Market data unavailable ({type(error).__name__}).")


@st.fragment(run_every=60)
def scanner_panel():
    st.subheader("Scanner")
    st.caption("Score is a 0 to 100 sorting aid built from fixed weights. It is not a chance of profit. "
               "Indicators use completed daily bars; spreads are live quotes.")
    quotes = None
    if not demo:
        try:
            quotes = data.AlpacaData(cfg).quotes(list(bars))
        except Exception as error:
            st.warning(f"Quotes unavailable ({type(error).__name__}).")
    st.dataframe(scanner.scan(bars, cfg.filters, quotes), hide_index=True)


with market:
    if bars:
        scanner_panel()
        st.subheader("Buy and sell signals on the latest bar")
        approved = dict(validation.approved_strategies(cfg))
        found = []
        for name, strategy in STRATEGIES.items():
            for sym, df in bars.items():
                last = strategy.signals(df, approved.get(name)).iloc[-1]
                for side, column in (("Buy", "entry"), ("Sell", "exit")):
                    if last[column]:
                        found.append({"symbol": sym, "signal": side, "strategy": name,
                                      "approved for trading": name in approved})
        if found:
            st.dataframe(pd.DataFrame(found), hide_index=True)
        else:
            st.write("No signals today.")

with performance:
    st.subheader("Walk-forward validation")
    if cfg.validated_path.exists():
        report = json.loads(cfg.validated_path.read_text())
        st.caption(f"Data: {report['source']}. Generated {report['generated'][:10]}. "
                   "Only approved results from Alpaca data can place orders.")
        table = [{"strategy": n, "approved": r["approved"], **{k: round(r["out_of_sample"][k], 3) for k in
                  ("total_return", "sharpe", "max_drawdown", "profit_factor", "win_rate", "trades")},
                  "holdout_return": round(r["holdout"]["total_return"], 3) if r["holdout"] else None,
                  "why rejected": "; ".join(r["reasons"])} for n, r in report["strategies"].items()]
        st.dataframe(pd.DataFrame(table), hide_index=True)
    else:
        st.write("Nothing validated, so the bot will not buy. Run: python -m bot validate")
    st.subheader("Explore a backtest")
    st.caption("Uses all loaded history with default settings, so it is in-sample. Do not trade on it.")
    choice = st.selectbox("Strategy", list(STRATEGIES))
    if bars and st.button("Run backtest"):
        bench = bars[cfg.universe["benchmark"]]
        result = run_backtest(bars, bench, choice, cfg)
        buy_hold = bench["close"] / bench["close"].iloc[0] * 10_000
        line_chart({"Strategy": result.equity, "Buy and hold benchmark": buy_hold})
        st.dataframe(pd.DataFrame(result.metrics.items(), columns=["measure", "value"]), hide_index=True)

with planner:
    st.subheader("Growth simulator")
    a, b, c = st.columns(3)
    start = a.number_input("Starting capital ($)", 100.0, 1e8, 10_000.0, 500.0)
    target = b.number_input("Target capital ($)", 100.0, 1e9, 12_000.0, 500.0)
    months = c.number_input("Timeframe (months)", 1, 600, 24)
    max_loss = a.number_input("Maximum acceptable loss (%)", 1.0, 90.0, 10.0) / 100
    per_trade = b.number_input("Risk per trade (%)", 0.1, 5.0, 0.5, 0.1) / 100
    frequency = c.number_input("Trades per month", 1, 100, 6)
    win = a.slider("Assumed win rate", 0.0, 1.0, 0.40)
    reward = b.slider("Assumed average win (multiples of risk)", 0.1, 5.0, 1.6)
    cost = c.slider("Cost per trade (multiples of risk)", 0.0, 0.3, 0.03)
    need = simulator.required_returns(start, target, months)
    st.write(f"You need **{need['total']:.1%}** in total: **{need['monthly']:.2%} a month**, "
             f"or {need['annual']:.1%} a year, every year.")
    if need["annual"] > 0.15:
        st.warning("That is an aggressive goal. Very few traders sustain it. Do not raise risk to chase it.")
    history_r = {}
    if cfg.validated_path.exists():
        report = json.loads(cfg.validated_path.read_text())
        history_r = {n: r["r_multiples"] for n, r in report["strategies"].items() if len(r["r_multiples"]) >= 30}
    source = st.selectbox("Trade outcomes", ["My assumptions above", *history_r],
                          help="Or resample a strategy's out-of-sample backtest trades.")
    sim = simulator.monte_carlo(start, target, months, max_loss, per_trade, frequency, win, reward,
                                cost_r=cost, r_multiples=history_r.get(source))
    a, b, c, d = st.columns(4)
    a.metric("Ends below start", f"{sim['p_lose_money']:.1%}")
    b.metric("Hits your loss limit", f"{sim['p_hit_max_loss']:.1%}")
    c.metric("Ever reaches target", f"{sim['p_reach_target']:.1%}")
    d.metric("Median ending balance", f"${sim['percentiles'][50]:,.0f}")
    line_chart({f"{p}th percentile": pd.Series(v) for p, v in sim["bands"].items()})
    st.caption("These percentages describe the assumptions above, not the market. The defaults assume a "
               "very small edge that your bot may not have. A win rate near 0.396 is break-even, so set it lower to see a losing system.")
