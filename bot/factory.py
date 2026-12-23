"""Wires the real components together, and sets up logging."""
import logging
import socket
from logging.handlers import RotatingFileHandler

from .broker import AlpacaBroker
from .data import AlpacaData
from .database import Database
from .engine import Engine


def setup_logging(cfg):
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    handlers = [logging.StreamHandler(),
                RotatingFileHandler(cfg.log_dir / "bot.log", maxBytes=2_000_000, backupCount=5)]
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")


def build_engine(cfg):
    if not cfg.has_keys:
        raise SystemExit("No API keys. Copy .env.example to .env and add your Alpaca paper keys.")
    return Engine(cfg, AlpacaBroker(cfg), AlpacaData(cfg), Database(cfg.db_path))


def single_instance(port=47653):
    """Two engines at once could double-order. Holding a local port prevents that."""
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock.bind(("127.0.0.1", port))
    except OSError:
        raise SystemExit("The bot is already running on this computer.")
    return lock
