"""Settings (config.yaml) and secrets (.env). Secrets are never stored in config or logs."""
import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
LIVE_PHRASE = "I_ACCEPT_THE_RISK_OF_LOSING_REAL_MONEY"


@dataclass
class Config:
    universe: dict
    risk: dict
    costs: dict
    filters: dict
    validation: dict
    engine: dict
    data_dir: Path = ROOT / "data"
    log_dir: Path = ROOT / "logs"
    api_key: str = ""
    secret_key: str = ""
    paper: bool = True
    live_confirm: str = ""

    def __repr__(self):  # never leak keys into logs or tracebacks
        return f"Config(paper={self.paper}, has_keys={self.has_keys})"

    @property
    def has_keys(self):
        return bool(self.api_key and self.secret_key)

    @property
    def db_path(self):  # paper and live history are kept apart
        return self.data_dir / ("paper.db" if self.paper else "live.db")

    @property
    def validated_path(self):
        return self.data_dir / "validated.json"


def check(cfg):
    """Refuse dangerous settings instead of silently using them."""
    r = cfg.risk
    rules = [
        (0 < r["risk_per_trade"] <= 0.01, "risk_per_trade must be in (0, 0.01]"),
        (0 < r["max_total_exposure"] <= 1.0, "max_total_exposure must be <= 1.0 (no leverage)"),
        (0 < r["max_position_pct"] <= r["max_total_exposure"], "max_position_pct is invalid"),
        (0 < r["daily_loss_limit"] <= 0.05, "daily_loss_limit must be in (0, 0.05]"),
        (0 < r["max_drawdown"] <= 0.25, "max_drawdown must be in (0, 0.25]"),
        (0 < r["min_stop_pct"] <= r["max_stop_pct"] < 0.5, "stop percentages are invalid"),
        (r["stop_atr_mult"] > 0 and r["trail_atr_mult"] > 0 and r["take_profit_r"] > 0, "multipliers must be > 0"),
        (cfg.costs["execution_delay_bars"] >= 1, "execution_delay_bars must be >= 1 (0 is look-ahead)"),
    ]
    errors = [message for ok, message in rules if not ok]
    if errors:
        raise ValueError("Bad config: " + "; ".join(errors))
    return cfg


def load_config(path=None, env=True):
    if env:
        load_dotenv(ROOT / ".env")
    raw = yaml.safe_load(Path(path or ROOT / "config.yaml").read_text())
    cfg = Config(**raw)
    if env:
        cfg.api_key = os.getenv("ALPACA_API_KEY", "").strip()
        cfg.secret_key = os.getenv("ALPACA_SECRET_KEY", "").strip()
        cfg.paper = os.getenv("ALPACA_PAPER", "true").strip().lower() != "false"
        cfg.live_confirm = os.getenv("LIVE_TRADING_CONFIRM", "").strip()
    return check(cfg)
