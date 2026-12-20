"""Sellers (Step 19a): each seller's payment handles live in the database, and one of them is
"current" – new orders pay that seller. Every order (and win) remembers its seller.

Filled once from the SELLER_* lines in .env. Python, not SQL, because it reads config.
"""
import sqlite3
import time

from raffler import config


def up(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS sellers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        paypal TEXT, venmo TEXT, zelle TEXT, cashapp TEXT,
        active INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL)""")
    for table in ("orders", "wins"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if "seller_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN seller_id INTEGER")

    now = int(time.time())
    for name, h in config.SELLERS_FROM_ENV:
        conn.execute("INSERT OR IGNORE INTO sellers(name, paypal, venmo, zelle, cashapp, created_at) "
                     "VALUES(?,?,?,?,?,?)", (name, h["paypal"] or None, h["venmo"] or None, h["zelle"] or None,
                                             h["cashapp"] or None, now))

    row = (conn.execute("SELECT id FROM sellers WHERE lower(name)=lower(?)", (config.DEFAULT_SELLER,)).fetchone()
           or conn.execute("SELECT id FROM sellers ORDER BY id LIMIT 1").fetchone())
    if row is None:
        return
    first = row[0]
    # Everything sold before sellers existed was paid to the default seller.
    conn.execute("UPDATE orders SET seller_id=? WHERE seller_id IS NULL", (first,))
    conn.execute("UPDATE wins SET seller_id=? WHERE seller_id IS NULL", (first,))
    for key, value in (("seller:current", first), ("seller:since", now)):
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, str(value)))
