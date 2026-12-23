# Trading bot

A cautious, long-only, daily-bar trading bot for US stocks and ETFs using Alpaca.

**Read this first.** No software can promise profit. Many active traders lose money, and simply
holding an index fund often does better than trading. This bot is built to limit damage and to
tell you honestly when a strategy lacks evidence. "No trade" is a normal result.
It is educational software, not financial advice.

## 1. How it works

```
config.yaml + .env ──> settings and secrets
Alpaca data ──> indicators ──> 7 strategies ──┐
      SPY ──> market regime (trend/range/unfavorable) ──┤
validate (walk-forward) ──> data/validated.json ──────┤
                                                      v
                     risk rules ──> engine ──> Alpaca orders (stop + target attached)
                                      |  ^
                                      v  |
                                     SQLite  <──> Streamlit dashboard
```

| File | Plain-English job |
|---|---|
| `bot/indicators.py` | The maths: averages, RSI, MACD, ATR, VWAP |
| `bot/strategies.py` | When each of the 7 strategies wants to buy or sell |
| `bot/regime.py` | Is the market healthy enough to trade? |
| `bot/scanner.py` | Ranks symbols 0-100 (a sorting aid, **not** a probability) |
| `bot/risk.py` | How many shares, where the stop goes, when to shut down |
| `bot/backtest.py`, `metrics.py` | Replays history with costs |
| `bot/validation.py` | Tests settings on data they were not chosen on |
| `bot/engine.py` | The live/paper loop |
| `bot/broker.py`, `data.py`, `retry.py` | Talking to Alpaca |
| `bot/database.py` | Saves orders, equity, events |
| `bot/simulator.py` | Growth goals and Monte Carlo |
| `dashboard.py` | The web dashboard |

The bot and the dashboard are **two separate programs**. Closing the browser does not stop the bot.

## 2. Install (Python 3.11 or newer)

```bash
cd trading_bot
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest                   # everything should pass
cp .env.example .env               # Windows: copy .env.example .env
```

## 3. Try it without an account

```bash
python -m bot backtest --source synthetic --strategy vwap
python -m bot validate --source synthetic
streamlit run dashboard.py
```

Synthetic prices are random. They show the software runs, nothing more.

## 4. Paper trading (fake money)

1. Create a free account at alpaca.markets, open the **Paper** dashboard and generate API keys.
2. Put them in `.env`. Keep `ALPACA_PAPER=true`. On Mac/Linux run `chmod 600 .env`.
3. Set the paper balance close to what you would really invest. Use the account only for this bot.
4. `python -m bot validate` (needs about 6+ years of data; takes a minute or so).
5. In terminal 1: `python -m bot run`. In terminal 2: `streamlit run dashboard.py`.
6. Press **Start buying** (or `python -m bot enable`).

If validation rejects every strategy, **the bot will not buy. That is intended.** Do not loosen
the thresholds until something passes; that is how overfitting happens. Re-validate monthly
(results expire after 35 days).

The computer must be on and awake during US market hours. Buys happen 5 to 60 minutes after
the open (9:30 New York time).

Other commands: `scan`, `status`, `once` (one cycle), `disable`, `kill`, `reset-halt`.

## 5. The strategies

| Name | Buys when | Sells when |
|---|---|---|
| momentum | Strong rise over 60/120 days, above 50-day average | The rise turns negative |
| ma_crossover | Fast average crosses above slow | It crosses back |
| rsi | RSI climbs back out of "oversold" | RSI is "overbought" |
| macd | MACD crosses up while in an uptrend | MACD crosses down |
| volume_breakout | New high on unusually high volume | Breaks the 10-day low |
| vwap | Crosses above a rising multi-day VWAP | Falls below VWAP |
| mean_reversion | Unusually far below average, long trend still up | Returns to average |

MACD is also an optional confirmation filter for momentum and breakout. VWAP here is a rolling
20/50-**day** VWAP, not the intraday VWAP day traders use.

## 6. Risk controls (edit `config.yaml`)

- **Risk per trade 0.5%** (hard maximum 1%). With $10,000 you plan to lose about $50 if stopped.
- **Stop** 2×ATR below entry, **target** 3× the risk, **trailing stop** that only moves up.
- At most 20% in one position, 80% in total, 4 positions. Cash only: no leverage, shorts or options.
- **Daily loss 2%**: no more buys that day. **Drawdown 10%**: sell all and halt until `reset-halt`.
- No buys on stale quotes, old bars, wide spreads, or after price runs away.
- One buy per symbol per day, using an order ID that Alpaca will not accept twice.

**Limits you must understand.** A stop is not a guarantee: overnight gaps can fill far below it.
The drawdown and daily limits only work while the bot is running. Stops rest at Alpaca, so they
work when it is off, but an unfilled buy could also still fill then. Good-till-cancelled orders
expire after about 90 days (the running bot replaces them). Deposits and withdrawals distort the
daily and drawdown figures. With a small account, whole-share sizing may allow no trade at all.

## 7. Reading backtests honestly

Included: slippage, spread, fees, next-bar execution (`execution_delay_bars`), gaps through stops,
and stop-first when a bar touches both levels. Tests check that signals do not peek at the future.

`validate` chooses settings on about 2 years, tests on the next 6 months, and rolls forward.
The newest 20% of data is a **holdout**: reported, never used to choose. If you keep changing rules
after looking at it, it stops being a fair test.

Not solved:
- **Survivorship bias.** Default ETFs reduce it, but do not remove it. Picking today's famous
  stocks and testing the past will flatter results. CSV data including delisted names helps.
- **Luck.** Testing 7 strategies means the best may look good by chance.
- **Combined behaviour.** Each strategy is validated alone; the live bot can mix approved ones.
  The mix has not been backtested together.
- **Live differences.** Fills, spreads and the liquidity filter differ from the simulation.
- The S&P 500 comparison uses SPY. Sharpe and Sortino assume cash earns nothing.

CSV data: one file per symbol (`SPY.csv`: `date,open,high,low,close,volume`, split-adjusted), then
`python -m bot validate --source csv:my_folder`. CSV results never authorise orders.

## 8. Data feed

History uses Alpaca's consolidated (`sip`) daily bars up to yesterday. Live quotes default to the
free `iex` feed, which covers only one exchange, so spreads can look wider and symbols get skipped.
Check your plan if you see data permission errors.

## 9. Live trading (only after months of paper results)

Use separate live keys and set `ALPACA_PAPER=false` and
`LIVE_TRADING_CONFIRM=I_ACCEPT_THE_RISK_OF_LOSING_REAL_MONEY`. Then run
`python -m bot authorize-live` and type the phrase. Buying is authorised for **24 hours** at a
time, on purpose. Protective exits keep working after it expires. Live history uses `data/live.db`.
Stop the engine before switching modes, and start small.

The dashboard listens on localhost only. It has no password, so do not expose it to a network.

## 10. Put it on GitHub

Create an empty **private** repository, then:

```bash
git init
git add .
git status            # .env, data/ and logs/ must NOT be listed
git commit -m "Initial trading bot"
git branch -M main
git remote add origin https://github.com/YOUR_NAME/trading-bot.git
git push -u origin main
```

If a key is ever committed, regenerate it in Alpaca immediately. Deleting the file is not enough.

## 11. What has been tested

**Tested automatically, offline:** indicators and signals (no look-ahead), position sizing, loss
limits, backtest fills and accounting, validation safety, scanner, simulator, engine decisions with
a fake broker (duplicates, stale quotes, emergency, stops, live authorisation, error recovery),
Alpaca request building and response reading with stand-in objects, dashboard loading in demo mode.

**NOT tested (needs your keys and market hours):** real login, real data downloads, order
acceptance, bracket/stop behaviour and replacement, partial fills, kill switch against a real
account, dashboard with a connected account. **No strategy has been tested on real market data.**

Paper checklist before trusting it: place a buy and see stop and target in Alpaca; restart the bot
and confirm no duplicate; watch a stop get raised; press the kill switch; disconnect the internet
for a few minutes and check `logs/bot.log`.

## 12. Ideas for improving it

Email or phone alerts; a test of the combined strategy mix; intraday data for true VWAP; running
on an always-on server; comparing paper fills with backtest assumptions. Change one thing at a
time and add a test with it.
