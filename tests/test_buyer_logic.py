import pytest

from helpers import BUYER, T0, order_in, product, win_statuses
from raffler.buyer import logic
from raffler.shared import stock
from raffler.shared.db import repo
from raffler.shared.orders import NotAllowed


# ─── check_limit (Step 4) ───

def test_check_limit_over_stock(conn, clock):
    pid = product(wins=2, limit=5)
    assert "Only 2 left" in stock.check_limit(BUYER, stock.get_live(pid), 3)


def test_check_limit_counts_open_orders(conn, clock):
    pid = product(wins=10, limit=3)
    order_in("paid", pid, qty=2)
    p = stock.get_live(pid)
    assert stock.check_limit(BUYER, p, 1) is None             # exactly at the limit
    msg = stock.check_limit(BUYER, p, 2)
    assert "Limit is 3 per person" in msg and "you can add 1 more" in msg


def test_check_limit_ignores_ended_orders(conn, clock):
    pid = product(wins=10, limit=3)
    order_in("expired", pid, qty=3)
    assert stock.check_limit(BUYER, stock.get_live(pid), 3) is None


# ─── cart ───

def test_add_and_change(conn, clock):
    pid = product(wins=2, limit=5)
    assert logic.add_to_cart(BUYER, pid)[0]
    assert logic.add_to_cart(BUYER, pid) == (True, "✅ Added **Box A** · 2 in cart")
    ok, msg = logic.add_to_cart(BUYER, pid)
    assert not ok and "Only 2 left" in msg
    assert logic.change_qty(BUYER, pid, +1).startswith("⚠️")
    assert logic.change_qty(BUYER, pid, -1) is None and repo.cart_qty(BUYER, pid) == 1
    assert logic.change_qty(BUYER, pid, -1) is None and repo.cart_qty(BUYER, pid) == 0
    assert logic.add_to_cart(BUYER, 999) == (False, "⚠️ That win just sold out.")


# ─── checkout ───

def test_checkout_partial_credit(conn, clock):
    pid = product(wins=3)
    repo.add_credit(BUYER, 500)
    logic.add_to_cart(BUYER, pid)
    o, problem = logic.checkout(BUYER, 99)
    assert problem is None and o.status == "awaiting_payment"
    assert (o.credit_used, o.due_cents, o.channel_id) == (500, 1000, 99)
    assert repo.get_credit(BUYER) == 0 and repo.cart_lines(BUYER) == []


def test_checkout_fully_paid_by_credit(conn, clock):
    pid = product(wins=3)
    repo.add_credit(BUYER, 5000)
    logic.add_to_cart(BUYER, pid)
    o, _ = logic.checkout(BUYER, 1)
    assert o.status == "paid" and o.due_cents == 0 and win_statuses(o.code) == ["sold"]
    assert repo.get_credit(BUYER) == 3500


def test_checkout_takes_soonest_expiring(conn, clock):
    pid = product(wins=3)  # expiries T0+9000, +9001, +9002
    repo.set_cart_qty(BUYER, pid, 2)
    o, _ = logic.checkout(BUYER, 1)
    assert [w.expires_at for w in repo.order_wins(o.code)] == [T0 + 9000, T0 + 9001]


def test_checkout_removes_sold_out_line(conn, clock):
    pid = product(wins=1)
    logic.add_to_cart(BUYER, pid)
    logic.add_to_cart(43, pid)
    o1, p1 = logic.checkout(43, 1)
    assert o1 is not None and p1 is None
    o2, p2 = logic.checkout(BUYER, 1)  # the last unit is gone
    assert o2 is None and "sold out or expired, so it was removed" in p2
    assert repo.cart_lines(BUYER) == []


def test_checkout_empty_and_over_limit(conn, clock):
    assert logic.checkout(BUYER, 1) == (None, "Your cart is empty.")
    pid = product(wins=5, limit=1)
    repo.set_cart_qty(BUYER, pid, 2)
    o, problem = logic.checkout(BUYER, 1)
    assert o is None and "Limit is 1 per person" in problem
    assert repo.cart_qty(BUYER, pid) == 2  # kept, so the buyer can lower it


def test_checkout_marks_stock_dirty(conn, clock):
    stock.take_dirty()
    logic.add_to_cart(BUYER, product())
    assert not stock.take_dirty()  # carts don't change stock
    logic.checkout(BUYER, 1)
    assert stock.take_dirty() and not stock.take_dirty()


# ─── order card ───

def test_owns(conn, clock):
    code = order_in("awaiting_payment", product())
    assert logic.owns(BUYER, code).code == code
    with pytest.raises(NotAllowed, match="not your order"):
        logic.owns(43, code)
    assert logic.owns(43, code, is_staff=True).code == code
    with pytest.raises(NotAllowed, match="Order not found"):
        logic.owns(BUYER, "SH-NOPE")


def test_pay_method_and_payment_sent(conn, clock):
    code = order_in("awaiting_payment", product())
    repo.update_order(code, pay_method=None)
    with pytest.raises(NotAllowed, match="Pick how you paid"):
        logic.payment_sent(BUYER, code, "@me")
    assert logic.choose_pay_method(BUYER, code, "nope").pay_method is None
    assert logic.choose_pay_method(BUYER, code, "venmo").pay_method == "venmo"
    assert logic.clear_pay_method(BUYER, code).pay_method is None
    logic.choose_pay_method(BUYER, code, "zelle")
    assert logic.payment_sent(BUYER, code, " @me ").paid_from == "@me"
    assert [e.action for e in repo.events_for_order(code)] == ["pay_method"] * 3 + ["payment_sent"]


def test_buyer_cancel_only_unpaid(conn, clock):
    pid = product()
    code = order_in("payment_sent", pid)
    with pytest.raises(NotAllowed, match="Only unpaid orders"):
        logic.cancel(BUYER, code)
    code2 = order_in("awaiting_payment", pid, code="SH-TEST0002")
    assert logic.cancel(BUYER, code2).status == "cancelled"
