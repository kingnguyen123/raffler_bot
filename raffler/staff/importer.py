"""CSV imports. These only touch the database; staff/commands.py sends the Discord messages afterwards.

Wins CSV  (one row per winning account):  Email, Product, Completion time
Orders CSV (orders placed on win accounts): email, orderNumber, product, tracking,
                                            isShipped, isDelivered, isCanceled
Column names are matched loosely, so small differences are fine.
"""
import csv
import io
import logging
import re
import time

from raffler import config
from raffler.shared import db, stock, util
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND

log = logging.getLogger("raffler.import")

WIN_EMAIL = ("email", "account", "login", "account email")
WIN_PRODUCT = ("product", "item", "product name", "name")
WIN_TIME = ("completion time", "expires", "expiry", "expires at", "expiration", "deadline", "complete by")
BOT_ORDER_STATUSES = ("payment_sent", "paid", "login_sent", "ordered", "shipped")


def _rows(text: str):
    """(row number as in a spreadsheet, row with normalized column names). The header is row 1."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    for n, row in enumerate(reader, start=2):
        yield n, {util.norm(k): (v or "").strip() for k, v in row.items() if k is not None}


def _pick(row: dict, names) -> str:
    for n in names:
        if row.get(n):
            return row[n]
    return ""


def _truthy(v: str) -> bool:
    return util.norm(v) in ("true", "yes", "1", "y")


def import_wins(text: str, fee_cents: int | None = None, limit: int | None = None,
                filename: str = "upload.csv") -> dict:
    """Add each future win as one unit of stock. Returns a summary."""
    started = time.perf_counter()
    log.info("import wins file=%s bytes=%d", filename, len(text.encode()))
    t = util.now()
    s = {"added": 0, "duplicates": 0, "expired": 0, "bad": 0, "rows": 0, "products": {}, "new_products": []}
    by_name = repo.products_by_norm_name()
    with db.transaction():
        for n, row in _rows(text):
            s["rows"] += 1
            email = _pick(row, WIN_EMAIL).lower() or None
            name = _pick(row, WIN_PRODUCT)
            when = _pick(row, WIN_TIME)
            if not name or not when:
                s["bad"] += 1
                log.debug("row=%d reason=missing_%s", n, "product" if not name else "time")
                continue
            try:
                exp = util.parse_time(when)
            except ValueError:
                s["bad"] += 1
                log.debug("row=%d reason=bad_time value=%r", n, when)
                continue
            if exp <= t:
                s["expired"] += 1
                log.debug("row=%d reason=expired email=%s", n, util.mask_email(email))
                continue
            p = by_name.get(util.norm(name))
            if p is not None and p.kind == IN_HAND:
                s["bad"] += 1
                log.debug("row=%d reason=in_hand_product product=%s", n, p.id)
                continue
            if p is None:
                clean = re.sub(r"\s+", " ", name).strip()
                pid = repo.insert_product(clean, fee_cents if fee_cents is not None else -1,
                                          limit or config.DEFAULT_LIMIT, t)
                p = repo.get_product(pid)
                by_name[util.norm(clean)] = p
                s["new_products"].append(pid)
                log.info("import new product id=%s name=%r", pid, clean)
            if repo.insert_win(p.id, email, exp, "csv", t):
                s["added"] += 1
                s["products"][p.id] = s["products"].get(p.id, 0) + 1
                repo.update_product(p.id, announced=0)  # /drop announces it
            else:
                s["duplicates"] += 1
                log.debug("row=%d reason=duplicate email=%s", n, util.mask_email(email))
    if s["added"]:
        stock.mark_dirty()
    log.info("import wins done rows=%d added=%d duplicates=%d expired=%d bad=%d new_products=%d ms=%d",
             s["rows"], s["added"], s["duplicates"], s["expired"], s["bad"], len(s["new_products"]),
             (time.perf_counter() - started) * 1000)
    return s


def import_orders(text: str, filename: str = "upload.csv") -> tuple[dict, list]:
    """Mark win accounts that already have Target orders.

    Returns (summary, events). events = [(order_code, kind, data)] for orders sold through the bot,
    kind in: 'ordered', 'shipped', 'delivered', 'cancelled'.
    """
    started = time.perf_counter()
    log.info("import orders file=%s bytes=%d", filename, len(text.encode()))
    s = {"rows": 0, "removed_from_stock": 0, "bot_orders_updated": 0, "already_known": 0, "unknown": 0}
    events = []
    by_name = repo.products_by_norm_name()
    with db.transaction():
        for n, row in _rows(text):
            s["rows"] += 1
            email = _pick(row, ("email", "account", "account email")).lower()
            if not email:
                s["unknown"] += 1
                log.debug("row=%d reason=no_email", n)
                continue
            name = _pick(row, ("product", "item", "product name"))
            number = _pick(row, ("ordernumber", "order number", "order", "order id"))
            tracking = _pick(row, ("tracking", "tracking number"))
            canceled = _truthy(row.get("iscanceled", "") or row.get("iscancelled", "") or row.get("canceled", ""))
            shipped = _truthy(row.get("isshipped", "") or row.get("shipped", ""))
            delivered = _truthy(row.get("isdelivered", "") or row.get("delivered", ""))

            p = by_name.get(util.norm(name)) if name else None
            w = repo.find_win_for_import(email, p.id if p else None)
            if w is None:
                s["unknown"] += 1
                log.debug("row=%d reason=unknown_account email=%s", n, util.mask_email(email))
                continue

            o = repo.get_order(w.order_code) if w.order_code else None
            if o is not None and o.status in BOT_ORDER_STATUSES:
                data = {"number": number, "tracking": tracking}
                if canceled:
                    if o.status in ("login_sent", "ordered", "shipped"):
                        events.append((o.code, "cancelled", data))
                    else:
                        s["already_known"] += 1
                        continue
                elif delivered:
                    events.append((o.code, "delivered", data))
                elif shipped and o.status != "shipped":
                    events.append((o.code, "shipped", data))
                elif o.status == "login_sent":
                    events.append((o.code, "ordered", data))
                else:
                    s["already_known"] += 1
                    continue
                s["bot_orders_updated"] += 1
                continue

            if w.status == "available":
                repo.set_win(w.id, "cancelled" if canceled else "used", number or None)
                s["removed_from_stock"] += 1
                log.debug("row=%d win=%s removed_from_stock canceled=%s", n, w.id, canceled)
            else:
                s["already_known"] += 1
    if s["removed_from_stock"]:
        stock.mark_dirty()
    # one event per order and kind
    seen, unique = set(), []
    for e in events:
        if (e[0], e[1]) not in seen:
            seen.add((e[0], e[1]))
            unique.append(e)
    log.info("import orders done rows=%d removed=%d bot_orders=%d known=%d unknown=%d ms=%d", s["rows"],
             s["removed_from_stock"], s["bot_orders_updated"], s["already_known"], s["unknown"],
             (time.perf_counter() - started) * 1000)
    return s, unique
