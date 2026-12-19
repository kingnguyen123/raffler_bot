"""The old bot's database exactly as backend/database/db.py builds it, for upgrade tests."""
import sqlite3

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

MIGRATIONS = [
    ("orders", "order_msg_id", "INTEGER"),
    ("orders", "queue_msg_id", "INTEGER"),
    ("orders", "tracking", "TEXT"),
]


def build(path: str, with_columns: bool = True) -> None:
    """Make an old-bot database with some data in it. with_columns=False is an even older one."""
    c = sqlite3.connect(path)
    c.executescript(SCHEMA)
    if with_columns:
        for table, col, kind in MIGRATIONS:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
    t = 1_800_000_000
    c.executemany("INSERT INTO products(name, fee_cents, per_person_limit, created_at) VALUES(?,?,?,?)",
                  [("Pokémon TCG: Box A", 1500, 2, t), ("One Piece TCG: Box B", 2000, 3, t)])
    c.executemany("INSERT INTO wins(product_id, email, expires_at, status, order_code, source, created_at) "
                  "VALUES(?,?,?,?,?,?,?)",
                  [(1, "a@x.com", t + 9000, "available", None, "csv", t),
                   (1, "b@x.com", t + 9000, "sold", "SH-OLD00001", "csv", t),
                   (2, "c@x.com", t + 9000, "available", None, "csv", t)])
    c.execute("INSERT INTO orders(code, user_id, channel_id, status, total_cents, credit_used, due_cents, "
              "created_at, hold_until) VALUES('SH-OLD00001', 42, 7, 'paid', 1500, 0, 1500, ?, ?)", (t, t + 7200))
    c.execute("INSERT INTO order_items(order_code, product_id, product_name, fee_cents, qty) "
              "VALUES('SH-OLD00001', 1, 'Pokémon TCG: Box A', 1500, 1)")
    c.execute("INSERT INTO credits(user_id, cents) VALUES(42, 500)")
    c.execute("INSERT INTO shop_channels(user_id, channel_id) VALUES(42, 7)")
    c.execute("INSERT INTO settings(key, value) VALUES('ch:drops', '123')")
    c.commit()
    c.close()
