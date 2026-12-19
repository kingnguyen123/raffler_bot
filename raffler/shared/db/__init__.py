"""The SQLite connection and transactions.

All times are unix seconds (UTC); all money is in cents.

Rule: never `await` inside `with db.transaction():`. The bot runs on one thread,
so as long as nothing awaits inside the block, no other click can run in the
middle of it. That is what keeps two buyers from getting the same account.
"""
import contextlib
import os
import sqlite3

conn: sqlite3.Connection | None = None
_depth = 0


def connect(path: str) -> sqlite3.Connection:
    global conn, _depth
    if path != ":memory:" and os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)  # we issue BEGIN/COMMIT ourselves
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    _depth = 0
    return conn


@contextlib.contextmanager
def transaction():
    """One user action = one transaction. Re-entrant: inner calls join the outer one."""
    global _depth
    if _depth:
        _depth += 1
        try:
            yield conn
        finally:
            _depth -= 1
        return
    conn.execute("BEGIN IMMEDIATE")
    _depth = 1
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        _depth = 0
