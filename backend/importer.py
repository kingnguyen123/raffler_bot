"""CSV imports. These only touch the database; bot.py sends the Discord messages afterwards.

Wins CSV  (one row per winning account):  Email, Product, Completion time
Orders CSV (orders placed on win accounts): email, orderNumber, product, tracking,
                                            isShipped, isDelivered, isCanceled
Column names are matched loosely, so small differences are fine.
"""
import csv
import io
import re
import time

import config
from database import db

WIN_EMAIL = ("email", "account", "login", "account email")
WIN_PRODUCT = ("product", "item", "product name", "name")
WIN_TIME = ("completion time", "expires", "expiry", "expires at", "expiration", "deadline", "complete by")


def norm(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "")).strip().lower()


def _rows(text: str):
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    for row in reader:
        yield {norm(k): (v or "").strip() for k, v in row.items() if k is not None}


def _pick(row, names):
    for n in names:
        if row.get(n):
            return row[n]
    return ""


def _truthy(v: str) -> bool:
    return norm(v) in ("true", "yes", "1", "y")


def find_product(name: str):
    target = norm(name)
    for p in db.q("SELECT * FROM products WHERE active=1"):
        if norm(p["name"]) == target:
            return p
    return None


def import_wins(text: str, parse_time, fee_cents: int | None = None, limit: int | None = None) -> dict:
    """Add each future win as one unit of stock. Returns a summary."""
    t = int(time.time())
    s = {"added": 0, "duplicates": 0, "expired": 0, "bad": 0, "rows": 0, "products": {}, "new_products": []}
    for row in _rows(text):
        s["rows"] += 1
        email = _pick(row, WIN_EMAIL).lower() or None
        name = _pick(row, WIN_PRODUCT)
        when = _pick(row, WIN_TIME)
        if not name or not when:
            s["bad"] += 1
            continue
        try:
            exp = parse_time(when)
        except ValueError:
            s["bad"] += 1
            continue
        if exp <= t:
            s["expired"] += 1
            continue
        p = find_product(name)
        if p is None:
            cur = db.conn.execute(
                "INSERT INTO products(name, fee_cents, qty, per_person_limit, expires_at, created_at) "
                "VALUES(?,?,0,?,0,?)",
                (re.sub(r"\s+", " ", name).strip(), fee_cents if fee_cents is not None else -1,
                 limit or config.DEFAULT_LIMIT, t))
            p = db.q1("SELECT * FROM products WHERE id=?", (cur.lastrowid,))
            s["new_products"].append(p["id"])
        cur = db.conn.execute("INSERT OR IGNORE INTO wins(product_id, email, expires_at, status, source, created_at) "
                              "VALUES(?,?,?, 'available', 'csv', ?)", (p["id"], email, exp, t))
        if cur.rowcount:
            s["added"] += 1
            s["products"][p["id"]] = s["products"].get(p["id"], 0) + 1
            db.conn.execute("UPDATE products SET announced=0 WHERE id=?", (p["id"],))  # /drop announces it
        else:
            s["duplicates"] += 1
    db.conn.commit()
    return s


def import_orders(text: str) -> tuple[dict, list]:
    """Mark win accounts that already have Target orders.

    Returns (summary, events). events = [(order_code, kind, data)] for orders sold through the bot,
    kind in: 'ordered', 'shipped', 'delivered', 'cancelled'.
    """
    s = {"rows": 0, "removed_from_stock": 0, "bot_orders_updated": 0, "already_known": 0, "unknown": 0}
    events = []
    for row in _rows(text):
        s["rows"] += 1
        email = _pick(row, ("email", "account", "account email")).lower()
        if not email:
            s["unknown"] += 1
            continue
        name = _pick(row, ("product", "item", "product name"))
        number = _pick(row, ("ordernumber", "order number", "order", "order id"))
        tracking = _pick(row, ("tracking", "tracking number"))
        canceled = _truthy(row.get("iscanceled", "") or row.get("iscancelled", "") or row.get("canceled", ""))
        shipped = _truthy(row.get("isshipped", "") or row.get("shipped", ""))
        delivered = _truthy(row.get("isdelivered", "") or row.get("delivered", ""))

        p = find_product(name) if name else None
        args = [email]
        sql = "SELECT * FROM wins WHERE lower(email)=?"
        if p:
            sql += " AND product_id=?"
            args.append(p["id"])
        sql += " ORDER BY (order_code IS NOT NULL) DESC, expires_at DESC LIMIT 1"
        w = db.q1(sql, args)
        if w is None:
            s["unknown"] += 1
            continue

        o = db.q1("SELECT * FROM orders WHERE code=?", (w["order_code"],)) if w["order_code"] else None
        if o is not None and o["status"] in ("payment_sent", "paid", "login_sent", "ordered", "shipped"):
            data = {"number": number, "tracking": tracking}
            if canceled:
                if o["status"] in ("login_sent", "ordered", "shipped"):
                    events.append((o["code"], "cancelled", data))
                else:
                    s["already_known"] += 1
                    continue
            elif delivered:
                events.append((o["code"], "delivered", data))
            elif shipped and o["status"] != "shipped":
                events.append((o["code"], "shipped", data))
            elif o["status"] == "login_sent":
                events.append((o["code"], "ordered", data))
            else:
                s["already_known"] += 1
                continue
            s["bot_orders_updated"] += 1
            continue

        if w["status"] == "available":
            db.conn.execute("UPDATE wins SET status=?, target_order=? WHERE id=?",
                            ("cancelled" if canceled else "used", number or None, w["id"]))
            s["removed_from_stock"] += 1
        else:
            s["already_known"] += 1
    db.conn.commit()
    # one event per order
    seen, unique = set(), []
    for e in events:
        if (e[0], e[1]) not in seen:
            seen.add((e[0], e[1]))
            unique.append(e)
    return s, unique
