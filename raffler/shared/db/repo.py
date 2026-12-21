"""Every SQL query the bot runs. No other file contains SQL.

Functions take plain values, return models from models.py, and never commit:
the caller wraps one user action in `with db.transaction():`. Outside a
transaction each statement saves on its own.
"""
import json
import logging
import sqlite3
from collections.abc import Iterable, Sequence

from raffler.shared import db, util
from raffler.shared.db.models import (ACTIVE_STATUSES, OPEN_STATUSES, CartLine, Event, LiveProduct, Order,
                                      RAFFLE, OrderItem, Product, ProductSummary, Seller, Win)

log = logging.getLogger("raffler.db")


def _q(sql: str, args: Sequence = ()) -> list[sqlite3.Row]:
    return db.conn.execute(sql, args).fetchall()


def _q1(sql: str, args: Sequence = ()) -> sqlite3.Row | None:
    return db.conn.execute(sql, args).fetchone()


def _ex(sql: str, args: Sequence = ()) -> sqlite3.Cursor:
    return db.conn.execute(sql, args)


def _marks(items: Sequence) -> str:
    """'?,?,?' for an IN (...) list."""
    return ",".join("?" * len(items))


def _set_clause(model: type, fields: dict, key: str) -> str:
    """'a=?, b=?' after checking every name is a real column, so a name can never become SQL."""
    bad = set(fields) - (model.field_names() - {key})
    if bad:
        raise ValueError(f"unknown {model.__name__} field(s): {', '.join(sorted(bad))}")
    return ", ".join(f"{k}=?" for k in fields)


# ═════════════════════════ products ═════════════════════════

def get_product(product_id: int) -> Product | None:
    row = _q1("SELECT * FROM products WHERE id=?", (product_id,))
    return Product.from_row(row) if row else None


def products_by_norm_name() -> dict[str, Product]:
    """{normalized name: product} for every active product. Build once per import."""
    out: dict[str, Product] = {}
    for row in _q("SELECT * FROM products WHERE active=1 ORDER BY id"):
        out.setdefault(util.norm(row["name"]), Product.from_row(row))  # oldest wins, like the old loop
    return out


def find_product_by_name(name: str) -> Product | None:
    return products_by_norm_name().get(util.norm(name))


def insert_product(name: str, fee_cents: int, per_person_limit: int, now: int,
                   image_url: str | None = None, kind: str = RAFFLE) -> int:
    """Add a product with no stock. Returns its id."""
    cur = _ex("INSERT INTO products(name, fee_cents, qty, per_person_limit, expires_at, image_url, created_at, kind) "
              "VALUES(?,?,0,?,0,?,?,?)", (name, fee_cents, per_person_limit, image_url, now, kind))
    return cur.lastrowid


def update_product(product_id: int, **fields) -> None:
    if fields:
        _ex(f"UPDATE products SET {_set_clause(Product, fields, 'id')} WHERE id=?", (*fields.values(), product_id))


def deactivate_product(product_id: int) -> None:
    _ex("UPDATE products SET active=0 WHERE id=?", (product_id,))


def mark_announced(product_ids: Iterable[int], flag: bool) -> None:
    ids = list(product_ids)
    if ids:
        _ex(f"UPDATE products SET announced=? WHERE id IN ({_marks(ids)})", (int(flag), *ids))


def product_autocomplete(text: str, limit: int = 25) -> list[Product]:
    """Newest active products whose name contains text (among the newest 100)."""
    text = text.lower()
    rows = _q("SELECT * FROM products WHERE active=1 ORDER BY id DESC LIMIT 100")
    return [Product.from_row(r) for r in rows if text in r["name"].lower()][:limit]


# ═════════════════════════ live stock ═════════════════════════

_LIVE_SQL = """
SELECT p.*, COUNT(w.id) AS stock, MIN(w.expires_at) AS next_exp,
       (SELECT COUNT(*) FROM wins w2 WHERE w2.product_id=p.id AND w2.expires_at>?) AS total
FROM products p JOIN wins w ON w.product_id=p.id AND w.status='available' AND w.expires_at>?
WHERE p.active=1 AND p.fee_cents>=0 {extra}
GROUP BY p.id ORDER BY next_exp, p.id
"""


def live_products(now: int, query: str | None = None) -> list[LiveProduct]:
    """Products on sale: active, with a fee and at least one available win. Soonest expiry first."""
    rows = [LiveProduct.from_row(r) for r in _q(_LIVE_SQL.format(extra=""), (now, now))]
    if query:
        rows = [p for p in rows if query.lower() in p.name.lower()]
    return rows


def get_live(product_id: int, now: int) -> LiveProduct | None:
    row = _q1(_LIVE_SQL.format(extra="AND p.id=?"), (now, now, product_id))
    return LiveProduct.from_row(row) if row else None


def product_list_rows(now: int, limit: int = 25) -> list[ProductSummary]:
    """The newest active products with their stock counts, for /product list."""
    rows = _q("""SELECT p.*,
        (SELECT COUNT(*) FROM wins w WHERE w.product_id=p.id AND w.status='available' AND w.expires_at>?) AS avail,
        (SELECT COUNT(*) FROM wins w WHERE w.product_id=p.id AND w.status IN ('reserved','sold')) AS pending,
        (SELECT MIN(expires_at) FROM wins w WHERE w.product_id=p.id AND w.status='available' AND w.expires_at>?) AS nx
        FROM products p WHERE p.active=1 ORDER BY p.id DESC LIMIT ?""", (now, now, limit))
    return [ProductSummary.from_row(r) for r in rows]


def sold_last_day(now: int) -> dict[int, int]:
    """{product_id: units} in orders from the last 24 hours that weren't expired or cancelled."""
    rows = _q("SELECT oi.product_id, SUM(oi.qty) AS n FROM order_items oi JOIN orders o ON o.code=oi.order_code "
              "WHERE o.created_at>? AND o.status NOT IN ('expired','cancelled') GROUP BY oi.product_id",
              (now - 86400,))
    return {r["product_id"]: r["n"] for r in rows}


# ═════════════════════════ wins ═════════════════════════

def insert_win(product_id: int, email: str | None, expires_at: int, source: str, now: int) -> bool:
    """Add one available win. Returns False when the same product/email/expiry is already there."""
    cur = _ex("INSERT OR IGNORE INTO wins(product_id, email, expires_at, status, source, created_at) "
              "VALUES(?,?,?,'available',?,?)", (product_id, email, expires_at, source, now))
    return cur.rowcount > 0


def allocate(order_code: str, product_id: int, qty: int, status: str, now: int) -> int:
    """Give an order the soonest-expiring available wins. Returns how many were assigned."""
    ids = [r["id"] for r in _q("SELECT id FROM wins WHERE product_id=? AND status='available' AND expires_at>? "
                               "ORDER BY expires_at, id LIMIT ?", (product_id, now, qty))]
    if ids:
        _ex(f"UPDATE wins SET status=?, order_code=? WHERE id IN ({_marks(ids)})", (status, order_code, *ids))
    log.debug("allocate order=%s product=%s wanted=%s wins=%s status=%s", order_code, product_id, qty, ids, status)
    return len(ids)


def set_wins(order_code: str, from_statuses: Sequence[str], to_status: str) -> int:
    """Move an order's wins in from_statuses to to_status. Returns how many moved."""
    cur = _ex(f"UPDATE wins SET status=? WHERE order_code=? AND status IN ({_marks(from_statuses)})",
              (to_status, order_code, *from_statuses))
    log.debug("set_wins order=%s from=%s to=%s moved=%s", order_code, ",".join(from_statuses), to_status, cur.rowcount)
    return cur.rowcount


def release_wins(order_code: str) -> int:
    """Put an unpaid order's reserved wins back on sale. Returns how many."""
    cur = _ex("UPDATE wins SET status='available', order_code=NULL WHERE order_code=? AND status='reserved'",
              (order_code,))
    log.debug("release_wins order=%s moved=%s", order_code, cur.rowcount)
    return cur.rowcount


def wins_expired_between(since: int, now: int) -> int:
    """How many available wins passed their expiry in (since, now]. The stock card needs a redraw if any did."""
    return _q1("SELECT COUNT(*) AS n FROM wins WHERE status='available' AND expires_at>? AND expires_at<=?",
               (since, now))["n"]


def set_win(win_id: int, status: str, target_order: str | None = None) -> None:
    """Used by the orders import for wins that were used outside the bot."""
    _ex("UPDATE wins SET status=?, target_order=? WHERE id=?", (status, target_order, win_id))


def count_available(product_id: int, now: int) -> int:
    return _q1("SELECT COUNT(*) AS n FROM wins WHERE product_id=? AND status='available' AND expires_at>?",
               (product_id, now))["n"]


def order_wins(order_code: str, statuses: Sequence[str] | None = None) -> list[Win]:
    sql, args = "SELECT * FROM wins WHERE order_code=?", [order_code]
    if statuses:
        sql += f" AND status IN ({_marks(statuses)})"
        args += list(statuses)
    return [Win.from_row(r) for r in _q(sql + " ORDER BY expires_at, id", args)]


def min_expiry(order_code: str, status: str) -> int | None:
    """Soonest expiry among an order's wins in this status, or None."""
    return _q1("SELECT MIN(expires_at) AS t FROM wins WHERE order_code=? AND status=?", (order_code, status))["t"]


def find_win_for_import(email: str, product_id: int | None = None) -> Win | None:
    """The win an orders-CSV row is about: ones in a bot order first, then the latest expiry."""
    sql, args = "SELECT * FROM wins WHERE lower(email)=?", [email.lower()]
    if product_id is not None:
        sql += " AND product_id=?"
        args.append(product_id)
    row = _q1(sql + " ORDER BY (order_code IS NOT NULL) DESC, expires_at DESC LIMIT 1", args)
    return Win.from_row(row) if row else None


# ═════════════════════════ orders ═════════════════════════

def get_order(code: str) -> Order | None:
    row = _q1("SELECT * FROM orders WHERE code=?", (code.strip().upper(),))
    return Order.from_row(row) if row else None


def code_exists(code: str) -> bool:
    return _q1("SELECT 1 FROM orders WHERE code=?", (code,)) is not None


def insert_order(code: str, user_id: int, channel_id: int | None, status: str, total_cents: int,
                 credit_used: int, due_cents: int, created_at: int, hold_until: int) -> None:
    _ex("INSERT INTO orders(code, user_id, channel_id, status, total_cents, credit_used, due_cents, "
        "created_at, hold_until) VALUES(?,?,?,?,?,?,?,?,?)",
        (code, user_id, channel_id, status, total_cents, credit_used, due_cents, created_at, hold_until))


def insert_order_item(order_code: str, product_id: int, product_name: str, fee_cents: int, qty: int,
                      kind: str = RAFFLE) -> None:
    _ex("INSERT INTO order_items(order_code, product_id, product_name, fee_cents, qty, kind) VALUES(?,?,?,?,?,?)",
        (order_code, product_id, product_name, fee_cents, qty, kind))


def order_kinds(order_code: str) -> set[str]:
    """Which kinds of item an order holds: {RAFFLE}, {IN_HAND} or both."""
    return {r["kind"] for r in _q("SELECT DISTINCT kind FROM order_items WHERE order_code=?", (order_code,))}


def move_items(from_code: str, to_code: str, kind: str) -> None:
    """Move one kind of item, and its wins or units, to another order (splitting a mixed order)."""
    _ex("UPDATE order_items SET order_code=? WHERE order_code=? AND kind=?", (to_code, from_code, kind))
    _ex("UPDATE wins SET order_code=? WHERE order_code=? AND product_id IN (SELECT id FROM products WHERE kind=?)",
        (to_code, from_code, kind))


def child_orders(parent_code: str) -> list[Order]:
    return [Order.from_row(r) for r in _q("SELECT * FROM orders WHERE parent_code=? ORDER BY created_at",
                                          (parent_code,))]


def last_address(user_id: int) -> str | None:
    """The shipping address (JSON) on this buyer's latest order that has one, to fill the form in."""
    row = _q1("SELECT ship_address FROM orders WHERE user_id=? AND ship_address IS NOT NULL "
              "ORDER BY created_at DESC LIMIT 1", (user_id,))
    return row["ship_address"] if row else None


def order_items(order_code: str) -> list[OrderItem]:
    return [OrderItem.from_row(r) for r in _q("SELECT * FROM order_items WHERE order_code=? ORDER BY id",
                                              (order_code,))]


def update_order(code: str, **fields) -> None:
    """Change order columns, e.g. update_order(code, status='paid', pay_method='venmo')."""
    if fields:
        _ex(f"UPDATE orders SET {_set_clause(Order, fields, 'code')} WHERE code=?", (*fields.values(), code))


def orders_for_user(user_id: int, limit: int = 12) -> list[Order]:
    rows = _q("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (user_id, limit))
    return [Order.from_row(r) for r in rows]


def open_order_count(user_id: int) -> int:
    return _q1(f"SELECT COUNT(*) AS n FROM orders WHERE user_id=? AND status IN ({_marks(OPEN_STATUSES)})",
               (user_id, *OPEN_STATUSES))["n"]


def user_holding(user_id: int, product_id: int) -> int:
    """Units of a product in this buyer's active orders (for the per-person limit)."""
    return _q1("SELECT COALESCE(SUM(oi.qty),0) AS n FROM order_items oi JOIN orders o ON o.code=oi.order_code "
               f"WHERE o.user_id=? AND oi.product_id=? AND o.status IN ({_marks(ACTIVE_STATUSES)})",
               (user_id, product_id, *ACTIVE_STATUSES))["n"]


def orders_in_queue_thread(thread_id: int) -> list[Order]:
    """Every order whose staff card is in this queue post."""
    return [Order.from_row(r) for r in _q("SELECT * FROM orders WHERE queue_thread_id=? ORDER BY created_at",
                                          (thread_id,))]


def queue_orders(statuses: Sequence[str]) -> list[tuple[Order, int]]:
    """Orders in these statuses with the time they reached it, oldest wait first: [(order, since)]."""
    rows = _q(f"""SELECT o.*, COALESCE((SELECT MAX(e.at) FROM events e WHERE e.order_code=o.code
                                               AND e.to_status=o.status), o.created_at) AS since
                  FROM orders o WHERE o.status IN ({_marks(statuses)}) ORDER BY since, o.code""", tuple(statuses))
    return [(Order.from_row(r), r["since"]) for r in rows]


# ═════════════════════════ sellers ═════════════════════════

def sellers(active_only: bool = True) -> list[Seller]:
    sql = "SELECT * FROM sellers" + (" WHERE active=1" if active_only else "") + " ORDER BY id"
    return [Seller.from_row(r) for r in _q(sql)]


def get_seller(seller_id: int | None) -> Seller | None:
    row = _q1("SELECT * FROM sellers WHERE id=?", (seller_id,)) if seller_id else None
    return Seller.from_row(row) if row else None


def seller_by_name(name: str) -> Seller | None:
    row = _q1("SELECT * FROM sellers WHERE lower(name)=lower(?)", (name.strip(),))
    return Seller.from_row(row) if row else None


def update_seller(seller_id: int, **fields) -> None:
    if fields:
        _ex(f"UPDATE sellers SET {_set_clause(Seller, fields, 'id')} WHERE id=?", (*fields.values(), seller_id))


def sales_since(seller_id: int, since: int) -> tuple[int, int]:
    """(orders, fees in cents) placed for this seller since a time, not counting expired or cancelled."""
    row = _q1("SELECT COUNT(*) AS n, COALESCE(SUM(total_cents),0) AS cents FROM orders WHERE seller_id=? "
              "AND created_at>=? AND status NOT IN ('expired','cancelled')", (seller_id, since))
    return row["n"], row["cents"]


def count_status(*statuses: str) -> int:
    return _q1(f"SELECT COUNT(*) AS n FROM orders WHERE status IN ({_marks(statuses)})", statuses)["n"]


def orders_for_account(email: str, statuses: Sequence[str]) -> list[Order]:
    """Orders in these statuses that use this win account (sold or used wins), oldest first."""
    rows = _q(f"SELECT DISTINCT o.* FROM orders o JOIN wins w ON w.order_code=o.code "
              f"WHERE lower(w.email)=? AND w.status IN ('sold','used') AND o.status IN ({_marks(statuses)}) "
              f"ORDER BY o.created_at, o.code", (email.lower(), *statuses))
    return [Order.from_row(r) for r in rows]


def set_account_number(order_code: str, email: str, number: str) -> int:
    """Save the retailer order number on every win of this order that uses this account."""
    return _ex("UPDATE wins SET target_order=? WHERE order_code=? AND lower(email)=? AND status IN ('sold','used')",
               (number, order_code, email.lower())).rowcount


def last_event_at(order_code: str, action: str) -> int | None:
    return _q1("SELECT MAX(at) AS t FROM events WHERE order_code=? AND action=?", (order_code, action))["t"]


def expired_holds(now: int) -> list[Order]:
    """Unpaid orders whose hold has run out."""
    rows = _q("SELECT * FROM orders WHERE status='awaiting_payment' AND hold_until<?", (now,))
    return [Order.from_row(r) for r in rows]


# ═════════════════════════ carts ═════════════════════════

def cart_lines(user_id: int) -> list[CartLine]:
    rows = _q("SELECT c.product_id, c.qty, p.name, p.fee_cents, p.kind FROM carts c JOIN products p ON p.id=c.product_id "
              "WHERE c.user_id=? ORDER BY p.id", (user_id,))
    return [CartLine.from_row(r) for r in rows]


def cart_qty(user_id: int, product_id: int) -> int:
    row = _q1("SELECT qty FROM carts WHERE user_id=? AND product_id=?", (user_id, product_id))
    return row["qty"] if row else 0


def cart_count(user_id: int) -> int:
    return _q1("SELECT COALESCE(SUM(qty),0) AS n FROM carts WHERE user_id=?", (user_id,))["n"]


def set_cart_qty(user_id: int, product_id: int, qty: int) -> None:
    """Set how many of a product are in the cart. 0 (or less) removes it."""
    if qty <= 0:
        _ex("DELETE FROM carts WHERE user_id=? AND product_id=?", (user_id, product_id))
    else:
        _ex("INSERT INTO carts(user_id, product_id, qty) VALUES(?,?,?) "
            "ON CONFLICT(user_id, product_id) DO UPDATE SET qty=excluded.qty", (user_id, product_id, qty))


def clear_cart(user_id: int) -> None:
    _ex("DELETE FROM carts WHERE user_id=?", (user_id,))


def remove_product_from_carts(product_id: int) -> None:
    _ex("DELETE FROM carts WHERE product_id=?", (product_id,))


# ═════════════════════════ store credit ═════════════════════════

def get_credit(user_id: int) -> int:
    row = _q1("SELECT cents FROM credits WHERE user_id=?", (user_id,))
    return row["cents"] if row else 0


def add_credit(user_id: int, cents: int) -> int:
    """Add (or with a negative amount, take) store credit. Returns the new balance."""
    before = get_credit(user_id)
    _ex("INSERT INTO credits(user_id, cents) VALUES(?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET cents=cents+excluded.cents", (user_id, cents))
    after = before + cents
    log.info("credit user=%s change=%s before=%s after=%s", user_id, cents, before, after)
    return after


# ═════════════════════════ shops / threads ═════════════════════════

def get_shop(user_id: int) -> int | None:
    """The buyer's shop channel or thread id."""
    row = _q1("SELECT channel_id FROM shop_channels WHERE user_id=?", (user_id,))
    return row["channel_id"] if row else None


def set_shop(user_id: int, channel_id: int) -> None:
    _ex("INSERT INTO shop_channels(user_id, channel_id) VALUES(?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET channel_id=excluded.channel_id", (user_id, channel_id))


def all_shops() -> dict[int, int]:
    """{user_id: channel_id} for every buyer with a shop."""
    return {r["user_id"]: r["channel_id"] for r in _q("SELECT user_id, channel_id FROM shop_channels")}


# ═════════════════════════ settings ═════════════════════════
# Read on every click (msg:*, ch:*, cat:* ids), so they're kept in memory.

_settings: dict[str, str] = {}


def load_settings() -> None:
    """Fill the in-memory copy. Call once after connecting."""
    _settings.clear()
    _settings.update({r["key"]: r["value"] for r in _q("SELECT key, value FROM settings")})


def get_setting(key: str, default: str | None = None) -> str | None:
    return _settings.get(key, default)


def set_setting(key: str, value) -> None:
    value = str(value)
    _ex("INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    _settings[key] = value


# ═════════════════════════ events ═════════════════════════

def add_event(actor_id: int | None, order_code: str | None, action: str, from_status: str | None = None,
              to_status: str | None = None, data: dict | None = None) -> None:
    """One line of an order's permanent history. actor_id is None for the bot itself."""
    _ex("INSERT INTO events(at, actor_id, order_code, action, from_status, to_status, data) "
        "VALUES(?,?,?,?,?,?,?)",
        (util.now(), actor_id, order_code, action, from_status, to_status,
         json.dumps(data, ensure_ascii=False, sort_keys=True) if data else None))


def events_for_order(order_code: str) -> list[Event]:
    rows = _q("SELECT * FROM events WHERE order_code=? ORDER BY at, id", (order_code,))
    return [Event.from_row(r) for r in rows]
