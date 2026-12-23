"""SQLite storage. A new short-lived connection per call keeps the dashboard and engine from clashing."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders(client_order_id TEXT PRIMARY KEY, broker_id TEXT, symbol TEXT,
  side TEXT, type TEXT, qty REAL, filled_qty REAL, filled_price REAL, status TEXT,
  submitted_at TEXT, filled_at TEXT);
CREATE TABLE IF NOT EXISTS equity(ts TEXT PRIMARY KEY, equity REAL, cash REAL, exposure REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts TEXT, level TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS positions(symbol TEXT PRIMARY KEY, strategy TEXT, stop REAL, target REAL,
  highest REAL);
"""


def now():
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(self.path, timeout=15)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()

    def query(self, sql, args=()):
        with self._connect() as con:
            return [dict(r) for r in con.execute(sql, args).fetchall()]

    def execute(self, sql, args=()):
        with self._connect() as con:
            con.execute(sql, args)

    def get(self, key, default=None):
        rows = self.query("SELECT value FROM state WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set(self, key, value):
        self.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(value)))

    def event(self, level, message):
        self.execute("INSERT INTO events(ts,level,message) VALUES(?,?,?)", (now(), level, message))

    def record_equity(self, equity, cash, exposure):
        self.execute("INSERT OR REPLACE INTO equity VALUES(?,?,?,?)", (now(), equity, cash, exposure))

    def upsert_order(self, o):
        self.execute("INSERT OR REPLACE INTO orders VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (o.client_order_id, o.id, o.symbol, o.side, o.type, o.qty, o.filled_qty,
                      o.filled_price, o.status, str(o.submitted_at or ""), str(o.filled_at or "")))

    def position(self, symbol):
        rows = self.query("SELECT * FROM positions WHERE symbol=?", (symbol,))
        return rows[0] if rows else None

    def save_position(self, symbol, strategy, stop, target, highest):
        self.execute("INSERT OR REPLACE INTO positions VALUES(?,?,?,?,?)",
                     (symbol, strategy, stop, target, highest))

    def closed_trades(self):
        """Realised profit per sell fill, using the average purchase price. Excludes broker fees."""
        held, result = {}, []
        for o in self.query("SELECT * FROM orders WHERE filled_qty>0 ORDER BY filled_at, submitted_at"):
            qty, price = o["filled_qty"], o["filled_price"]
            have, cost = held.get(o["symbol"], (0.0, 0.0))
            if o["side"] == "buy":
                held[o["symbol"]] = (have + qty, cost + qty * price)
            elif have > 0:
                sold, average = min(qty, have), cost / have
                result.append({"closed": o["filled_at"], "symbol": o["symbol"], "qty": sold,
                               "entry": average, "exit": price, "pnl": sold * (price - average)})
                held[o["symbol"]] = (have - sold, average * (have - sold))
        return result
