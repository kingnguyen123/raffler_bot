-- In-hand items: products you have on hand and ship yourself (not raffle wins).
-- Each unit of stock is a row in wins with no email and a far-off expiry, so holds,
-- cancels and the per-person limit work the same way as for wins.
ALTER TABLE products ADD COLUMN kind TEXT NOT NULL DEFAULT 'raffle';      -- raffle | inhand
ALTER TABLE order_items ADD COLUMN kind TEXT NOT NULL DEFAULT 'raffle';
ALTER TABLE orders ADD COLUMN ship_address TEXT;     -- JSON, in-hand orders only
ALTER TABLE orders ADD COLUMN shipped_at INTEGER;
ALTER TABLE orders ADD COLUMN parent_code TEXT;      -- set on the shipping order split off a mixed order
CREATE INDEX IF NOT EXISTS orders_parent ON orders(parent_code);
