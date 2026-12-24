"""SQLite storage. One connection, shared by all threads behind a lock."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from engine import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    name TEXT PRIMARY KEY, currency TEXT, cash REAL, start_cash REAL, peak REAL, halted INTEGER DEFAULT 0, opened_at TEXT);
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY, book TEXT, symbol TEXT, strategy TEXT, quantity REAL, entry_price REAL, fees REAL DEFAULT 0,
    stop REAL, target REAL, opened_at TEXT, details TEXT, UNIQUE (book, symbol));
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY, book TEXT, symbol TEXT, strategy TEXT, quantity REAL, entry_price REAL, exit_price REAL,
    fees REAL, pnl REAL, pnl_pct REAL, reason TEXT, opened_at TEXT, closed_at TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY, time TEXT, book TEXT, symbol TEXT, side TEXT, quantity REAL, price REAL, fee REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS equity (book TEXT, time TEXT, value REAL, PRIMARY KEY (book, time));
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, kind TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS setups (id INTEGER PRIMARY KEY, date TEXT, symbol TEXT, status TEXT, details TEXT, UNIQUE (date, symbol));
CREATE TABLE IF NOT EXISTS store (key TEXT PRIMARY KEY, value TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path=None):
        self.path = path = Path(path or config.DATABASE_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.RLock()
        self._db.executescript(SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """All or nothing: a crash can never leave cash and shares out of step. One inside another belongs to the outer one."""
        with self._lock:
            if self._db.in_transaction:
                yield
                return
            self._db.execute("BEGIN")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def run(self, sql: str, *values) -> None:
        with self._lock:
            self._db.execute(sql, values)

    def rows(self, sql: str, *values) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, values)]

    def row(self, sql: str, *values) -> Optional[dict]:
        found = self.rows(sql, *values)
        return found[0] if found else None

    def get(self, key: str, default: Any = None) -> Any:
        found = self.row("SELECT value FROM store WHERE key = ?", key)
        return json.loads(found["value"]) if found else default

    def set(self, key: str, value: Any) -> None:
        self.run("INSERT INTO store VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                 key, json.dumps(value))

    def event(self, kind: str, text: str) -> None:
        self.run("INSERT INTO events (time, kind, text) VALUES (?, ?, ?)", now(), kind, text)

    def thin_equity(self) -> None:
        """Keep every value of the last week, one an hour for three months, and one a day before that. The first one of an
        account stays, because its gain is counted from there."""
        ago = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        self.run("""DELETE FROM equity WHERE rowid IN (SELECT rowid FROM (
            SELECT rowid, ROW_NUMBER() OVER (PARTITION BY book, substr(time, 1, CASE WHEN time < ? THEN 10 ELSE 13 END) ORDER BY time DESC) AS newer,
                   ROW_NUMBER() OVER (PARTITION BY book ORDER BY time) AS place FROM equity WHERE time < ?) WHERE newer > 1 AND place > 1)""", ago(90), ago(7))

    def back_up(self) -> None:
        """A complete copy beside the database, one for each day of the week."""
        folder = self.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        copy, part = folder / f"{self.path.stem}-{datetime.now():%A}.db".lower(), folder / f"{self.path.stem}.part"
        part.unlink(missing_ok=True)
        target = sqlite3.connect(part)
        with self._lock:
            self._db.backup(target)
        target.close()
        part.replace(copy)

    def close(self) -> None:
        self._db.close()
