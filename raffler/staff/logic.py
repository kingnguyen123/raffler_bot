"""Every staff rule, with no Discord import. The buttons and commands call one function each."""
import dataclasses
import logging

from raffler import config
from raffler.shared import db, orders, sellers, stock, util
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND, IN_HAND_EXPIRES, RAFFLE
from raffler.shared.orders import NotAllowed, Result

log = logging.getLogger("raffler.staff")


# ═════════════════════════ order actions ═════════════════════════

def verify(staff_id: int, code: str) -> Result:
    return orders.transition(code, "verify", staff_id)


def reject(staff_id: int, code: str) -> Result:
    return orders.transition(code, "reject", staff_id)


def cancel(staff_id: int, code: str) -> Result:
    result = orders.transition(code, "cancel", staff_id)
    stock.mark_dirty()
    return result


def login_template(code: str) -> str:
    """The pre-filled login text: one 'Account n: email' line per sold win. Only the email is sent."""
    wins = repo.order_wins(code, ("sold",))
    text = "\n".join(f"Account {i}: {w.email or ''}" for i, w in enumerate(wins, 1))
    return (text or "Email: ")[:1500]


def send_login(staff_id: int, code: str, accounts: int) -> Result:
    """Mark the login as sent. The login text itself is never stored or logged."""
    return orders.transition(code, "send_login", staff_id, accounts=accounts)


def ship(staff_id: int, code: str, tracking: str) -> Result:
    """An in-hand order went out: save the tracking number."""
    tracking = " ".join((tracking or "").split())
    if not tracking:
        raise NotAllowed("Enter the tracking number.")
    return orders.transition(code, "ship", staff_id, tracking=tracking)


def complete(staff_id: int, code: str, number: str | None = None) -> Result:
    """number: the retailer order (confirmation) number, saved on the order when given."""
    number = (number or "").strip() or None
    return orders.transition(code, "complete", staff_id, number=number)


def target_cancel(staff_id: int | None, code: str) -> Result:
    """outcome is 'choose' (buyer picks new account or refund) or 'refund' (no replacements left)."""
    return orders.transition(code, "target_cancel", staff_id)


def buyer_fault(staff_id: int, code: str) -> Result:
    return orders.transition(code, "buyer_fault", staff_id)


def refunded(staff_id: int, code: str) -> Result:
    return orders.transition(code, "refunded", staff_id)


_IMPORT_ACTIONS = {"ordered": "placed", "shipped": "shipped", "delivered": "complete", "cancelled": "target_cancel"}


def apply_import_event(code: str, kind: str, data: dict) -> Result | None:
    """Apply one row of the orders CSV to a bot order. None if the order has moved on since."""
    try:
        return orders.transition(code, _IMPORT_ACTIONS[kind], None,
                                 number=data.get("number") or None, tracking=data.get("tracking") or None)
    except NotAllowed as e:
        log.info("import event skipped order=%s kind=%s reason=%s", code, kind, e)
        return None


# ═════════════════════════ products ═════════════════════════

def product_add(staff_id: int, name: str, fee: str, limit: int | None = None, image_url: str | None = None,
                quantity: int | None = None, expires: str | None = None, in_hand: bool = False) -> str:
    """Add a product, or set the fee of an existing one, plus optional stock. Returns the reply.

    Raffle product: fee is the win fee; quantity + expires add wins without a CSV.
    In-hand product (in_hand=True): fee is the full price including shipping; quantity adds units on hand.
    """
    name = name.strip()
    existing = repo.find_product_by_name(name)
    if existing is not None and in_hand and existing.kind != IN_HAND:
        raise NotAllowed(f"**{util.short(existing.name)}** is already a raffle product. Use a different name.")
    in_hand = in_hand or (existing is not None and existing.kind == IN_HAND)
    try:
        fee_cents = util.parse_money(fee)
        exp = util.parse_time(expires) if quantity and not in_hand else None
    except ValueError as e:
        raise NotAllowed(f"Couldn't read that: {e}")
    now = util.now()
    if in_hand:
        exp = IN_HAND_EXPIRES
        if existing is None and not quantity:
            raise NotAllowed("Add **quantity**: how many you have on hand.")
    elif quantity and exp <= now:
        raise NotAllowed("That expiry time is in the past.")
    kind = IN_HAND if in_hand else RAFFLE
    with db.transaction():
        if existing is None:
            pid = repo.insert_product(name, fee_cents, limit or config.DEFAULT_LIMIT, now, image_url, kind)
        else:
            pid = existing.id
            repo.update_product(pid, fee_cents=fee_cents)
        for _ in range(max(0, quantity or 0)):
            repo.insert_win(pid, None, exp, "inhand" if in_hand else "manual", now)
        repo.update_product(pid, announced=0)
    log.info("product add id=%s name=%r kind=%s fee=%s quantity=%s by=%s", pid, name, kind, fee_cents, quantity,
             staff_id)
    stock.mark_dirty()
    if in_hand:
        added = f" and added {quantity} on hand" if quantity else ""
        return (f"Saved in-hand item **{util.short(name)}** at {util.money(fee_cents)} (shipping included){added}. "
                f"Run **/drop** to announce it.")
    return (f"Saved **{util.short(name)}** at {util.money(fee_cents)}"
            + (f" with {quantity} wins expiring <t:{exp}:f>" if quantity else "") + ". Run **/drop** to announce it.")


def product_edit(staff_id: int, product_id: int, fee: str | None = None, limit: int | None = None,
                 name: str | None = None, image_url: str | None = None) -> str:
    if repo.get_product(product_id) is None:
        raise NotAllowed("Product not found.")
    changes = {}
    try:
        if fee:
            changes["fee_cents"] = util.parse_money(fee)
        if limit is not None:
            changes["per_person_limit"] = max(1, limit)
        if name:
            changes["name"] = name.strip()
        if image_url is not None:
            changes["image_url"] = image_url or None
    except ValueError as e:
        raise NotAllowed(f"Couldn't read that: {e}")
    if not changes:
        raise NotAllowed("Nothing to change.")
    with db.transaction():
        repo.update_product(product_id, **changes)
    log.info("product edit id=%s changes=%s by=%s", product_id, changes, staff_id)
    stock.mark_dirty()
    return f"Updated product #{product_id}."


def product_remove(staff_id: int, product_id: int) -> str:
    with db.transaction():
        repo.deactivate_product(product_id)
        repo.remove_product_from_carts(product_id)
    log.info("product remove id=%s by=%s", product_id, staff_id)
    stock.mark_dirty()
    return f"Removed product #{product_id} from the store."


def product_list() -> str:
    lines = []
    for p in repo.product_list_rows(util.now()):
        fee = util.money(p.fee_cents) if p.fee_cents >= 0 else "⚠️ **no fee – hidden**"
        when = " · 📦 in hand" if p.kind == IN_HAND else (f" · next expiry <t:{p.nx}:R>" if p.nx else "")
        lines.append(f"`#{p.id}` **{util.short(p.name)}** · {fee} · {p.avail} available · {p.pending} in orders"
                     f" · limit {p.per_person_limit}{when}")
    return ("\n".join(lines) or "No products.")[:1990]


# ═════════════════════════ drops and credit ═════════════════════════

def drop_candidates():
    """Products on sale that haven't been announced yet."""
    return [p for p in stock.live_products() if not p.announced]


def drop_may_ping(now: int) -> bool:
    """One Drop Alerts ping per cooldown window."""
    last = int(repo.get_setting("last_drop_ping", "0") or 0)
    return now - last >= config.DROP_PING_COOLDOWN_MINUTES * 60


def mark_dropped(product_ids: list[int], pinged: bool, staff_id: int) -> None:
    with db.transaction():
        repo.mark_announced(product_ids, True)
        if pinged:
            repo.set_setting("last_drop_ping", util.now())
    log.info("drop products=%s pinged=%s by=%s", product_ids, pinged, staff_id)
    stock.mark_dirty()


def give_credit(staff_id: int, user_id: int, amount: str) -> int:
    """Add (or with a minus sign, take) store credit. Returns the new balance."""
    try:
        neg = amount.strip().startswith("-")
        cents = util.parse_money(amount.strip().lstrip("-")) * (-1 if neg else 1)
    except ValueError:
        raise NotAllowed("Enter an amount like 5 or -5.")
    with db.transaction():
        balance = repo.add_credit(user_id, cents)
        repo.add_event(staff_id, None, "credit_add", data={"user": user_id, "cents": cents, "balance": balance})
    return balance


# ═════════════════════════ sellers: who gets paid ═════════════════════════

def use_seller(staff_id: int, seller_id: int) -> "sellers.Seller":
    """New orders pay this seller from now on. Orders already placed keep their seller."""
    seller = repo.get_seller(seller_id)
    if seller is None or not seller.active:
        raise NotAllowed("Seller not found.")
    if not sellers.handles(seller):
        raise NotAllowed(f"**{seller.name}** has no payment handles yet. Add one with /payment edit first.")
    before = sellers.current()
    if before is not None and before.id == seller.id:
        raise NotAllowed(f"Payments already go to **{seller.name}**.")
    with db.transaction():
        repo.set_setting("seller:current", seller.id)
        repo.set_setting("seller:since", util.now())
        repo.add_event(staff_id, None, "payment_switch",
                       data={"from": before.name if before else None, "to": seller.name})
    log.info("payment switch from=%s to=%s by=%s", before.name if before else None, seller.name, staff_id)
    stock.mark_dirty("queue_summary")
    return seller


def edit_seller(staff_id: int, seller_id: int, **changes: str | None) -> "sellers.Seller":
    """Change payment handles. Type "none" to remove a method. Takes effect for new orders right away."""
    seller = repo.get_seller(seller_id)
    if seller is None:
        raise NotAllowed("Seller not found.")
    fields = {}
    for key, value in changes.items():
        if key not in sellers.METHODS or value is None:
            continue
        value = value.strip()
        fields[key] = None if value.lower() in ("", "none", "-") else value[:80]
    if not fields:
        raise NotAllowed("Nothing to change. Fill in at least one of paypal, venmo, zelle or cashapp.")
    after = dataclasses.replace(seller, **fields)
    if not sellers.handles(after):
        raise NotAllowed("A seller needs at least one payment method.")
    with db.transaction():
        repo.update_seller(seller.id, **fields)
        repo.add_event(staff_id, None, "seller_edit", data={"seller": seller.name, **fields})
    log.info("seller edit seller=%s fields=%s by=%s", seller.name, fields, staff_id)
    stock.mark_dirty("queue_summary")
    return repo.get_seller(seller.id)
