"""Command line: python -m bot <command>"""
import argparse
import sys

from . import data, scanner, validation
from .backtest import run_backtest
from .config import load_config
from .factory import build_engine, setup_logging, single_instance
from .strategies import STRATEGIES


def get_data(cfg, source, years):
    symbols = cfg.universe["symbols"]
    if source == "synthetic":
        bars = data.synthetic_data(symbols)
    elif source.startswith("csv:"):
        bars = data.load_csv_dir(source[4:])
    else:
        if not cfg.has_keys:
            raise SystemExit("Alpaca data needs API keys in .env (or use --source synthetic).")
        bars = data.AlpacaData(cfg).history(symbols, int(years * 365))
    bench = cfg.universe["benchmark"]
    if bench not in bars:
        raise SystemExit(f"Benchmark {bench} is missing from the data")
    return bars, bars[bench]


def show(stats):
    for key, value in stats.items():
        percent = any(w in key for w in ("return", "rate", "drawdown", "volatility"))
        print(f"  {key:24s} {value:10.2%}" if percent else f"  {key:24s} {value:10.2f}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m bot")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("backtest", "validate", "scan"):
        p = sub.add_parser(name)
        p.add_argument("--source", default="alpaca", help="alpaca | synthetic | csv:<folder>")
        p.add_argument("--years", type=float, default=8)
        if name == "backtest":
            p.add_argument("--strategy", choices=STRATEGIES, default="ma_crossover")
    for name in ("run", "once", "status", "enable", "disable", "kill", "reset-halt", "authorize-live"):
        sub.add_parser(name)
    args = parser.parse_args(argv)
    cfg = load_config()
    setup_logging(cfg)

    if args.command in ("backtest", "validate", "scan"):
        bars, bench = get_data(cfg, args.source, args.years)
        if args.source == "synthetic":
            print("*** SYNTHETIC DATA: checks the software only, not profitability ***")
        if args.command == "backtest":
            result = run_backtest(bars, bench, args.strategy, cfg)
            show(result.metrics)
            print("  (drawdown shutdown triggered)" if result.halted else "")
        elif args.command == "scan":
            print(scanner.scan(bars, cfg.filters)[["symbol", "score", "eligible", "rel_volume",
                                                   "momentum_20d", "volatility", "problems"]].to_string(index=False))
        else:
            report = validation.validate_all(bars, bench, cfg, args.source.split(":")[0])
            for name, r in report["strategies"].items():
                m = r["out_of_sample"]
                verdict = "APPROVED" if r["approved"] else "rejected: " + "; ".join(r["reasons"])
                print(f"{name:16s} trades={m['trades']:4d} return={m['total_return']:+.1%} "
                      f"sharpe={m['sharpe']:+.2f} maxDD={m['max_drawdown']:.1%}  {verdict}")
            print(f"Saved to {cfg.validated_path}")
        return 0

    engine = build_engine(cfg)
    if args.command == "run":
        lock = single_instance()
        print("Buying is OFF until you run `python -m bot enable` or press Start in the dashboard.")
        engine.run()
        lock.close()
    elif args.command == "once":
        lock = single_instance()
        print(engine.cycle())
        lock.close()
    elif args.command == "status":
        a = engine.broker.account()
        print(f"mode={'paper' if cfg.paper else 'LIVE'} equity={a.equity:.2f} cash={a.cash:.2f}")
        print(f"buying enabled={engine.db.get('enabled', False)} halted={engine.db.get('halted') or 'no'}")
        print(f"approved strategies={[n for n, _ in validation.approved_strategies(cfg)] or 'none (no trade)'}")
        for p in engine.broker.positions():
            print(f"  {p.symbol} qty={p.qty} entry={p.entry:.2f} now={p.price:.2f}")
    elif args.command in ("enable", "disable"):
        engine.db.set("enabled", args.command == "enable")
        print("Buying", args.command + "d")
    elif args.command == "kill":
        engine.emergency("manual kill switch")
    elif args.command == "reset-halt":
        if input("Type RESET to clear the emergency halt: ") == "RESET":
            engine.reset_halt()
    elif args.command == "authorize-live":
        typed = input("REAL MONEY can be lost. Type ENABLE LIVE TRADING to continue: ")
        print("Authorised for 24 hours." if engine.authorise_live(typed) else
              "Refused. Check ALPACA_PAPER=false, LIVE_TRADING_CONFIRM, and the typed phrase.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
