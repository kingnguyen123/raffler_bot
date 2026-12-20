"""Every buyer rule, with no Discord import. The buttons call one function each and show the result."""
import logging

from raffler import config
from raffler.shared import db, orders, stock, util
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND, Order
from raffler.shared.orders import NotAllowed, S

log = logging.getLogger("raffler.buyer")

# What each buyer last searched for (per user, kept in memory).
search_filters: dict[int, str] = {}


# ═════════════════════════ cart ═════════════════════════

def add_to_cart(uid: int, pid: int) -> tuple[bool, str]:
    """Add one of a product. Returns (ok, message for the store screen)."""
    p = stock.get_live(pid)
    if p is None:
        return False, "⚠️ That win just sold out."
    new_qty = repo.cart_qty(uid, pid) + 1
    err = stock.check_limit(uid, p, new_qty)
    if err:
        return False, f"⚠️ {err}"
    repo.set_cart_qty(uid, pid, new_qty)
    log.info("cart add user=%s product=%s qty=%s", uid, pid, new_qty)
    return True, f"✅ Added **{util.short(p.name)}** · {new_qty} in cart"


def change_qty(uid: int, pid: int, delta: int) -> str | None:
    """+1 checks stock and limit; -1 at quantity 1 removes the line. Returns a problem message or None."""
    qty = repo.cart_qty(uid, pid)
    if delta > 0:
        p = stock.get_live(pid)
        if p is None:
            return "⚠️ That win isn't available any more."
        err = stock.check_limit(uid, p, qty + 1)
        if err:
            return f"⚠️ {err}"
    repo.set_cart_qty(uid, pid, qty + delta)
    log.info("cart change user=%s product=%s qty=%s", uid, pid, max(0, qty + delta))
    return None


def remove_line(uid: int, pid: int) -> str:
    repo.set_cart_qty(uid, pid, 0)
    log.info("cart remove user=%s product=%s", uid, pid)
    return "Removed."


def empty_cart(uid: int) -> str:
    repo.clear_cart(uid)
    log.info("cart empty user=%s", uid)
    return "Cart emptied."


# ═════════════════════════ checkout ═════════════════════════

def needs_address(uid: int) -> bool:
    """True if the cart holds in-hand items, which ship to the buyer."""
    return any(line.kind == IN_HAND for line in repo.cart_lines(uid))


def checkout(uid: int, channel_id: int | None, ship_address: str | None = None) -> tuple[Order | None, str | None]:
    """Turn the cart into an order. Returns (order, None) or (None, problem).
    ship_address (JSON from shared/address.py) is needed when the cart has in-hand items."""
    lines = repo.cart_lines(uid)
    if not lines:
        return None, "Your cart is empty."
    problems, keep = [], []
    with db.transaction():
        for line in lines:
            p = stock.get_live(line.product_id)
            if p is None:
                repo.set_cart_qty(uid, line.product_id, 0)
                problems.append(f"**{util.short(line.name)}** sold out or expired, so it was removed.")
                continue
            err = stock.check_limit(uid, p, line.qty)
            if err:
                problems.append(err)
            keep.append(line)
    if problems:
        log.info("checkout refused user=%s problems=%d", uid, len(problems))
        return None, "\n".join(problems)

    # No awaits in here, so nobody else can grab the same accounts in between.
    try:
        with db.transaction():
            order = orders.create_order(uid, channel_id, keep, util.now(), ship_address)
            repo.clear_cart(uid)
    except NotAllowed as e:
        return None, str(e)
    stock.mark_dirty()
    return order, None


# ═════════════════════════ order card ═════════════════════════

def owns(uid: int, code: str, is_staff: bool = False) -> Order:
    """The order, if this user may act on it. Staff may act on any order."""
    o = repo.get_order(code)
    if o is None:
        raise NotAllowed("Order not found.")
    if o.user_id != uid and not is_staff:
        raise NotAllowed("That's not your order.")
    return o


def choose_pay_method(uid: int, code: str, method: str) -> Order:
    """Not a status change, but kept in the order's history."""
    o = repo.get_order(code)
    if o.status == S.AWAITING and method in config.PAYMENT_METHODS:
        with db.transaction():
            repo.update_order(o.code, pay_method=method)
            repo.add_event(uid, o.code, "pay_method", o.status, o.status, {"method": method})
        log.info("pay method order=%s method=%s by=%s", o.code, method, uid)
    return repo.get_order(code)


def clear_pay_method(uid: int, code: str) -> Order:
    o = repo.get_order(code)
    if o.status == S.AWAITING and o.pay_method:
        with db.transaction():
            repo.update_order(o.code, pay_method=None)
            repo.add_event(uid, o.code, "pay_method", o.status, o.status, {"method": None})
        log.info("pay method cleared order=%s by=%s", o.code, uid)
    return repo.get_order(code)


def payment_sent(uid: int, code: str, paid_from: str) -> Order:
    o = repo.get_order(code)
    if o is not None and o.status == S.AWAITING and not o.pay_method:
        raise NotAllowed("Pick how you paid first.")
    return orders.transition(code, "payment_sent", uid, paid_from=paid_from.strip()).order


def cancel(uid: int, code: str) -> Order:
    o = repo.get_order(code)
    if o is not None and o.status != S.AWAITING:  # staff can also cancel payment_sent; buyers can't
        raise NotAllowed("Only unpaid orders can be cancelled here. Type in your order thread for help.")
    result = orders.transition(code, "cancel", uid)
    stock.mark_dirty()
    return result.order


def placed(uid: int, code: str, number: str) -> Order:
    return orders.transition(code, "placed", uid, number=number.strip()).order


def new_account(uid: int, code: str) -> Order:
    result = orders.transition(code, "new_account", uid)
    stock.mark_dirty()
    return result.order


def ask_refund(uid: int, code: str) -> Order:
    return orders.transition(code, "ask_refund", uid).order
