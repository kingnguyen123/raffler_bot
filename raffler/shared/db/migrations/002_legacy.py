"""The old bot's column list and its version 1 qty conversion (backend/database/db.py init()).

Python, not SQL: the live database already has these columns, and
ALTER TABLE ADD COLUMN fails when the column exists, so check first.
"""
import sqlite3
import time

# (table, column, definition)
COLUMNS = [
    ("orders", "order_msg_id", "INTEGER"),
    ("orders", "queue_msg_id", "INTEGER"),
    ("orders", "tracking", "TEXT"),
]


def up(conn: sqlite3.Connection) -> None:
    for table, col, kind in COLUMNS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")

    # Version 1 kept a plain quantity on each product: turn it into win rows once.
    t = int(time.time())
    for pid, qty, expires_at in conn.execute("SELECT id, qty, expires_at FROM products WHERE qty>0").fetchall():
        conn.executemany(
            "INSERT INTO wins(product_id, email, expires_at, status, source, created_at) "
            "VALUES(?, NULL, ?, 'available', 'manual', ?)", [(pid, expires_at, t)] * qty)
        conn.execute("UPDATE products SET qty=0 WHERE id=?", (pid,))
