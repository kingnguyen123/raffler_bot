-- The schema of the old bot (backend/database/db.py SCHEMA), copied word for word.
-- Everything is IF NOT EXISTS, so it is safe on the live raffler.db.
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
