-- Phase 2 of the rewrite guide: indexes for the lookups the bot does on every click.
CREATE INDEX IF NOT EXISTS wins_order    ON wins(order_code);
CREATE INDEX IF NOT EXISTS orders_user   ON orders(user_id, created_at);
CREATE INDEX IF NOT EXISTS orders_hold   ON orders(status, hold_until);
CREATE INDEX IF NOT EXISTS items_order   ON order_items(order_code);
CREATE INDEX IF NOT EXISTS items_product ON order_items(product_id);

-- "Logging and debugging": a permanent history of each order.
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at INTEGER NOT NULL,
    actor_id INTEGER,          -- Discord user id, NULL for the bot itself
    order_code TEXT,
    action TEXT NOT NULL,      -- e.g. verify, import_orders, credit_add
    from_status TEXT,
    to_status TEXT,
    data TEXT                  -- JSON with the details
);
CREATE INDEX IF NOT EXISTS events_order ON events(order_code, at);
