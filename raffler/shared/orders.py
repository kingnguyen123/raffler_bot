"""The order state machine: every status change goes through transition().

One table (TRANSITIONS) says which moves are allowed. transition() checks the
move, does its side effects (wins, credit, extra fields), saves the new status
and writes one events row, all in one transaction. Buttons never set a status
themselves.
"""
import logging
import random
import string
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from raffler import config
from raffler.shared import db, util
from raffler.shared.db import repo
from raffler.shared.db.models import (ACTIVE_STATUSES, IN_HAND, OPEN_STATUSES, RAFFLE,  # noqa: F401 (re-exported)
                                      CartLine, Order)

log = logging.getLogger("raffler.orders")


class S(StrEnum):
    AWAITING = "awaiting_payment"
    SENT = "payment_sent"
    PAID = "paid"
    LOGIN = "login_sent"
    ORDERED = "ordered"
    SHIPPED = "shipped"
    COMPLETE = "complete"
    TCANCEL = "target_cancelled"
    REFUND_REQ = "refund_requested"
    REFUNDED = "refunded"
    CREDITED = "credited"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


# action: (allowed from, goes to)
TRANSITIONS: dict[str, tuple[set[S], S]] = {
    "payment_sent":  ({S.AWAITING}, S.SENT),
    "verify":        ({S.SENT}, S.PAID),
    "reject":        ({S.SENT}, S.AWAITING),
    "send_login":    ({S.PAID}, S.LOGIN),
    "placed":        ({S.LOGIN, S.ORDERED}, S.ORDERED),   # ORDERED too: the buyer can correct the number
    "shipped":       ({S.LOGIN, S.ORDERED}, S.SHIPPED),
    "ship":          ({S.PAID}, S.SHIPPED),                # in-hand orders: staff ship with tracking
    "complete":      ({S.LOGIN, S.ORDERED, S.SHIPPED}, S.COMPLETE),
    "target_cancel": ({S.LOGIN, S.ORDERED, S.SHIPPED}, S.TCANCEL),  # or REFUND_REQ when no replacements left
    "buyer_fault":   ({S.LOGIN, S.ORDERED, S.SHIPPED}, S.CREDITED),
    "new_account":   ({S.TCANCEL}, S.PAID),
    "ask_refund":    ({S.TCANCEL}, S.REFUND_REQ),
    "refunded":      ({S.REFUND_REQ}, S.REFUNDED),
    "cancel":        ({S.AWAITING, S.SENT}, S.CANCELLED),
    "expire":        ({S.AWAITING}, S.EXPIRED),
}

# Shown to the user when a move isn't allowed (usually a button on an out-of-date card).
MESSAGES = {
    "payment_sent": "This order isn't waiting for payment any more.",
    "verify": "This order isn't waiting for a payment check.",
    "reject": "This order isn't waiting for a payment check.",
    "send_login": "This order isn't waiting for a login.",
    "placed": "This order can't be updated right now.",
    "shipped": "This order can't be marked shipped right now.",
    "ship": "This order isn't waiting to be shipped.",
    "complete": "This order can't be completed yet.",
    "target_cancel": f"This order isn't at the {config.RETAILER} checkout step.",
    "buyer_fault": f"This order isn't at the {config.RETAILER} checkout step.",
    "new_account": "This order isn't waiting for a new account or refund choice.",
    "ask_refund": "This order isn't waiting for a new account or refund choice.",
    "refunded": "This order isn't waiting for a refund.",
    "cancel": "This order can't be cancelled any more.",
    "expire": "This order isn't waiting for payment.",
}

# Order progress bar on the buyer's card.
STEPS = ["Checked out", "Paid", "Verified", "Login", "Ordered", "Shipped"]
STEP_DONE = {"awaiting_payment": 1, "payment_sent": 2, "paid": 3, "login_sent": 4, "ordered": 5,
             "shipped": 6, "complete": 6}
# ...and for an order of in-hand items only.
SHIP_STEPS = ["Checked out", "Paid", "Verified", "Shipped", "Done"]
SHIP_STEP_DONE = {"awaiting_payment": 1, "payment_sent": 2, "paid": 3, "shipped": 4, "complete": 5}


class NotAllowed(Exception):
    """The message is shown to the user as-is."""


# The #order-queue forum: each order's post carries one tag for what it needs next.
# (key, name, emoji). The key is saved as tag:<key> in settings by /setup.
QUEUE_TAGS = [("verify", "Verify payment", "🔎"), ("login", "Send login", "🔑"), ("ship", "Ship", "📦"),
              ("waiting", "Waiting on buyer", "⏳"), ("tcancel", f"{config.RETAILER} cancelled", "⚠️"),
              ("refund", "Refund", "↩️"), ("done", "Done", "✅")]
FINISHED_STATUSES = ("complete", "refunded", "credited", "cancelled", "expired")
# Staff are pinged (role mention) only when the order waits on them.
STAFF_ACTION_STATUSES = ("payment_sent", "paid", "refund_requested")


def queue_tag(status: str, in_hand: bool = False) -> str:
    """The forum tag key for an order in this status."""
    if status == "payment_sent":
        return "verify"
    if status == "paid":
        return "ship" if in_hand else "login"
    if status == "target_cancelled":
        return "tcancel"
    if status == "refund_requested":
        return "refund"
    if status in FINISHED_STATUSES:
        return "done"
    return "waiting"  # awaiting_payment, login_sent, ordered, shipped


def is_in_hand(code: str) -> bool:
    """True for an order of in-hand items only (no raffle wins)."""
    return repo.order_kinds(code) == {IN_HAND}


def _raffle_only_step(o: Order) -> None:
    if is_in_hand(o.code):
        raise NotAllowed("This order is in-hand items only – use **Mark shipped** instead.")


@dataclass
class Result:
    order: Order          # the order after the change
    before: str           # old status
    outcome: str | None   # extra info, e.g. "refund" when target_cancel went straight to refund


# ═════════════════════════ side effects ═════════════════════════
# Each returns (target status, extra order fields, outcome). They run inside the transaction.

Effect = Callable[[Order, S, dict], tuple[S, dict, str | None]]


def _payment_sent(o, target, data):
    return target, {"paid_from": data["paid_from"]}, None


def _verify(o, target, data):
    repo.set_wins(o.code, ("reserved",), "sold")
    child = split_in_hand(o)
    if child:
        return target, child[1], f"split:{child[0]}"
    return target, {}, None


def _nothing(o, target, data):
    return target, {}, None


def _send_login(o, target, data):
    _raffle_only_step(o)
    deadline = util.now() + config.LOGIN_WINDOW_MINUTES * 60
    expiry = repo.min_expiry(o.code, "sold")
    if expiry:
        deadline = min(deadline, expiry)
    return target, {"login_deadline": deadline}, None


def _placed(o, target, data):
    repo.set_wins(o.code, ("sold",), "used")
    return target, {"target_order": data.get("number") or o.target_order}, None


def _shipped(o, target, data):
    repo.set_wins(o.code, ("sold",), "used")
    return target, {"target_order": data.get("number") or o.target_order,
                    "tracking": data.get("tracking") or o.tracking}, None


def _ship(o, target, data):
    if not is_in_hand(o.code):
        raise NotAllowed("Only in-hand orders are shipped by staff.")
    repo.set_wins(o.code, ("sold",), "used")
    return target, {"tracking": data.get("tracking") or None, "shipped_at": util.now()}, None


def _complete(o, target, data):
    repo.set_wins(o.code, ("sold",), "used")
    fields = {}
    if data.get("number"):
        fields["target_order"] = data["number"]
    if data.get("tracking"):
        fields["tracking"] = data["tracking"]
    return target, fields, None


def _target_cancel(o, target, data):
    _raffle_only_step(o)
    repo.set_wins(o.code, ("sold", "used"), "cancelled")
    if o.replacements < config.MAX_REPLACEMENTS:
        return S.TCANCEL, {}, "choose"
    return S.REFUND_REQ, {}, "refund"


def _buyer_fault(o, target, data):
    _raffle_only_step(o)
    repo.set_wins(o.code, ("sold", "used"), "cancelled")
    repo.add_credit(o.user_id, o.due_cents + o.credit_used)
    return target, {}, None


def _new_account(o, target, data):
    items = repo.order_items(o.code)
    now = util.now()
    for i in items:  # check everything before changing anything
        if repo.count_available(i.product_id, now) < i.qty:
            raise NotAllowed(f"No replacement accounts left for **{util.short(i.product_name)}** right now. "
                             f"You can pick **Refund**, or wait and try again after the next drop.")
    for i in items:
        repo.allocate(o.code, i.product_id, i.qty, "sold", now)
    return target, {"replacements": o.replacements + 1, "target_order": None, "tracking": None}, None


def _refunded(o, target, data):
    if o.credit_used:
        repo.add_credit(o.user_id, o.credit_used)
    return target, {}, None


def _release(o, target, data):
    """Unpaid order ends: wins go back on sale and any credit is returned."""
    repo.release_wins(o.code)
    if o.credit_used:
        repo.add_credit(o.user_id, o.credit_used)
    return target, {}, None


_EFFECTS: dict[str, Effect] = {
    "payment_sent": _payment_sent,
    "verify": _verify,
    "reject": _nothing,
    "send_login": _send_login,
    "placed": _placed,
    "shipped": _shipped,
    "ship": _ship,
    "complete": _complete,
    "target_cancel": _target_cancel,
    "buyer_fault": _buyer_fault,
    "new_account": _new_account,
    "ask_refund": _nothing,
    "refunded": _refunded,
    "cancel": _release,
    "expire": _release,
}
assert set(_EFFECTS) == set(TRANSITIONS), "every action needs a side-effect function"


def data_for_log(data: dict) -> dict:
    """The details worth keeping in events and logs, without anything like a password."""
    return {k: v for k, v in data.items() if not any(w in k.lower() for w in ("pass", "secret", "details", "login",
                                                                                "address"))}


# ═════════════════════════ the one door ═════════════════════════

def transition(code: str, action: str, actor_id: int | None, **data) -> Result:
    """Move an order by an action from TRANSITIONS. Raises NotAllowed and changes nothing if it can't."""
    allowed, target = TRANSITIONS[action]
    with db.transaction():
        order = repo.get_order(code)
        if order is None:
            raise NotAllowed("Order not found.")
        if order.status not in allowed:
            log.info("refused order=%s action=%s status=%s by=%s", order.code, action, order.status, actor_id)
            raise NotAllowed(MESSAGES.get(action, "This order can't do that right now."))
        target, fields, outcome = _EFFECTS[action](order, target, data)
        repo.update_order(order.code, status=str(target), **fields)
        repo.add_event(actor_id, order.code, action, order.status, str(target), data_for_log(data) or None)
    log.info("transition order=%s action=%s from=%s to=%s by=%s", order.code, action, order.status, target, actor_id)
    return Result(repo.get_order(order.code), order.status, outcome)


# ═════════════════════════ creating an order ═════════════════════════

_CODE_CHARS = string.ascii_uppercase + string.digits


def new_code() -> str:
    while True:
        code = "SH-" + "".join(random.choices(_CODE_CHARS, k=8))
        if not repo.code_exists(code):
            return code


def split_in_hand(o: Order) -> tuple[str, dict] | None:
    """A paid order holding raffle wins AND in-hand items: move the in-hand items to their own
    shipping order, so each part follows its own steps (login for the wins, shipping for the items).

    The buyer paid once; the money is divided between the two orders. Call inside a transaction.
    Returns (shipping order code, the changes for the original order), or None if there's nothing to split.
    """
    if repo.order_kinds(o.code) != {RAFFLE, IN_HAND}:
        return None
    ship_total = sum(i.fee_cents * i.qty for i in repo.order_items(o.code) if i.kind == IN_HAND)
    ship_due = min(o.due_cents, ship_total)      # cash first, then credit
    ship_credit = ship_total - ship_due
    code = new_code()
    repo.insert_order(code, o.user_id, o.channel_id, str(S.PAID), ship_total, ship_credit, ship_due,
                      o.created_at, o.hold_until)
    repo.update_order(code, pay_method=o.pay_method, paid_from=o.paid_from, ship_address=o.ship_address,
                      parent_code=o.code, seller_id=o.seller_id)
    repo.move_items(o.code, code, IN_HAND)
    repo.add_event(None, code, "split", None, str(S.PAID), {"from": o.code, "total": ship_total})
    repo.add_event(None, o.code, "split", o.status, o.status, {"to": code, "total": ship_total})
    log.info("split order=%s shipping_order=%s total=%s", o.code, code, ship_total)
    return code, {"total_cents": o.total_cents - ship_total, "due_cents": o.due_cents - ship_due,
                  "credit_used": o.credit_used - ship_credit, "ship_address": None}


def create_order(user_id: int, channel_id: int | None, lines: Sequence[CartLine], now: int,
                 ship_address: str | None = None) -> Order:
    """Turn cart lines into an order: allocate wins, take credit, write the checkout event.

    Call inside the checkout transaction, after checking stock and limits. Raises
    NotAllowed (and the caller's transaction rolls back) if a product ran short.
    ship_address (JSON) is needed when any line is an in-hand item.
    """
    if any(line.kind == IN_HAND for line in lines) and not ship_address:
        raise NotAllowed("Add your shipping address to check out in-hand items.")
    code = new_code()
    total = sum(line.qty * line.fee_cents for line in lines)
    credit = min(repo.get_credit(user_id), total)
    due = total - credit
    status = S.AWAITING if due > 0 else S.PAID
    with db.transaction():
        repo.insert_order(code, user_id, channel_id, str(status), total, credit, due, now,
                          now + config.HOLD_MINUTES * 60)
        seller = repo.get_setting("seller:current")
        if seller:  # new orders pay whoever is current now; a later switch doesn't change this order
            repo.update_order(code, seller_id=int(seller))
        for line in lines:
            got = repo.allocate(code, line.product_id, line.qty, "reserved" if due > 0 else "sold", now)
            if got < line.qty:
                raise NotAllowed(f"**{util.short(line.name)}** just sold out. Check your cart and try again.")
            repo.insert_order_item(code, line.product_id, line.name, line.fee_cents, line.qty, line.kind)
        if credit:
            repo.add_credit(user_id, -credit)
        repo.add_event(user_id, code, "checkout", None, str(status),
                       {"total": total, "credit": credit, "items": [[l.product_id, l.qty] for l in lines]})
        if ship_address and any(line.kind == IN_HAND for line in lines):
            repo.update_order(code, ship_address=ship_address)
        if status == S.PAID:  # paid in full with credit: split now, as verify would
            child = split_in_hand(repo.get_order(code))
            if child:
                repo.update_order(code, **child[1])
    log.info("checkout order=%s user=%s total=%s credit=%s due=%s status=%s", code, user_id, total, credit, due, status)
    return repo.get_order(code)
