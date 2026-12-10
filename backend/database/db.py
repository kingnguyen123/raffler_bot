"""SQLite storage. All times are unix seconds (UTC); all money is in cents.

Stock is tracked per winning account in the `wins` table:
  available → reserved (checked out, unpaid) → sold (paid) → used (ordered on Target)
  cancelled = Target cancelled it or it can't be used again.
A product with fee_cents = -1 has no price yet and stays hidden from the store.
"""
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    fee_cents INTEGER NOT NULL DEFAULT -1,
    qty INTEGER NOT NULL DEFAULT 0,
    per_person_limit INTEGER NOT NULL DEFAULT 3,
    expires_at INTEGER NOT NULL DEFAULT 0,
    image_url TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    announced INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS wins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    email TEXT,
    expires_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'available',
    order_code TEXT,
    target_order TEXT,
    source TEXT,
    created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS wins_unique ON wins(product_id, email, expires_at);
CREATE INDEX IF NOT EXISTS wins_stock ON wins(product_id, status, expires_at);
CREATE INDEX IF NOT EXISTS wins_email ON wins(email);
CREATE TABLE IF NOT EXISTS carts (
    user_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    qty INTEGER NOT NULL,
    PRIMARY KEY (user_id, product_id)
);
CREATE TABLE IF NOT EXISTS orders (
    code TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    channel_id INTEGER,
    status TEXT NOT NULL,
    total_cents INTEGER NOT NULL,
    credit_used INTEGER NOT NULL DEFAULT 0,
    due_cents INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    hold_until INTEGER NOT NULL,
    pay_method TEXT,
    paid_from TEXT,
    staff_msg_id INTEGER,
    replacements INTEGER NOT NULL DEFAULT 0,
    target_order TEXT,
    login_deadline INTEGER
);
CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code TEXT NOT NULL,
    product_id INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    fee_cents INTEGER NOT NULL,
    qty INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS shop_channels (
    user_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS credits (
    user_id INTEGER PRIMARY KEY,
    cents INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

# Columns added after the first version: (table, column, definition)
MIGRATIONS = [
    ("orders", "order_msg_id", "INTEGER"),
    ("orders", "queue_msg_id", "INTEGER"),
    ("orders", "tracking", "TEXT"),
]

conn: sqlite3.Connection | None = None


def init(path: str) -> None:
    global conn
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for table, col, kind in MIGRATIONS:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
    # Version 1 kept a plain quantity on each product: turn it into win rows once.
    t = int(time.time())
    for p in conn.execute("SELECT * FROM products WHERE qty>0").fetchall():
        for _ in range(p["qty"]):
            conn.execute("INSERT INTO wins(product_id, email, expires_at, status, source, created_at) "
                         "VALUES(?, NULL, ?, 'available', 'manual', ?)", (p["id"], p["expires_at"], t))
        conn.execute("UPDATE products SET qty=0 WHERE id=?", (p["id"],))
    conn.commit()


def q(sql, args=()):
    return conn.execute(sql, args).fetchall()


def q1(sql, args=()):
    return conn.execute(sql, args).fetchone()


def ex(sql, args=()):
    cur = conn.execute(sql, args)
    conn.commit()
    return cur


def get_setting(key, default=None):
    row = q1("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key, value) -> None:
    ex("INSERT INTO settings(key, value) VALUES(?, ?) "
       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def get_credit(user_id) -> int:
    row = q1("SELECT cents FROM credits WHERE user_id=?", (user_id,))
    return row["cents"] if row else 0


def add_credit(user_id, cents) -> None:
    ex("INSERT INTO credits(user_id, cents) VALUES(?, ?) "
       "ON CONFLICT(user_id) DO UPDATE SET cents=cents+excluded.cents", (user_id, cents))
