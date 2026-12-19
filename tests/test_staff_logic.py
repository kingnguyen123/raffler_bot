import pytest

from helpers import BUYER, STAFF, T0, order_in, product
from raffler import config
from raffler.shared import stock
from raffler.shared.db import repo
from raffler.shared.orders import NotAllowed
from raffler.staff import logic


def test_target_cancel_with_and_without_replacements(conn, clock):
    pid = product()
    a = order_in("login_sent", pid, code="SH-A")
    b = order_in("ordered", pid, code="SH-B", replacements=config.MAX_REPLACEMENTS)
    r = logic.target_cancel(STAFF, a)
    assert (r.outcome, r.order.status) == ("choose", "target_cancelled")
    r = logic.target_cancel(STAFF, b)
    assert (r.outcome, r.order.status) == ("refund", "refund_requested")


def test_buyer_fault_and_refunded(conn, clock):
    pid = product()
    a = order_in("shipped", pid, code="SH-A", credit_used=250)
    assert logic.buyer_fault(STAFF, a).order.status == "credited"
    assert repo.get_credit(BUYER) == 1250 + 250
    b = order_in("refund_requested", pid, code="SH-B", credit_used=100)
    logic.refunded(STAFF, b)
    assert repo.get_credit(BUYER) == 1600


def test_complete_refused_on_unpaid(conn, clock):
    code = order_in("awaiting_payment", product())
    with pytest.raises(NotAllowed, match="can't be completed yet"):
        logic.complete(STAFF, code)


def test_login_template(conn, clock):
    pid = product(wins=3)
    code = order_in("paid", pid, qty=2)
    assert logic.login_template(code) == "Account 1: BoxA0@x.com\nPassword: \n\nAccount 2: BoxA1@x.com\nPassword: "
    assert logic.login_template("SH-NONE") == "Email: \nPassword: "


def test_import_event_mapping(conn, clock):
    pid = product()
    code = order_in("login_sent", pid)
    assert logic.apply_import_event(code, "ordered", {"number": "T-1", "tracking": ""}).order.status == "ordered"
    o = logic.apply_import_event(code, "shipped", {"number": "", "tracking": "1Z"}).order
    assert (o.status, o.target_order, o.tracking) == ("shipped", "T-1", "1Z")
    assert logic.apply_import_event(code, "delivered", {"number": "", "tracking": ""}).order.status == "complete"
    assert logic.apply_import_event(code, "cancelled", {}) is None  # stale row: skipped, not an error


def test_product_add_edit_remove(conn, clock):
    msg = logic.product_add(STAFF, "  Box  Z ", "12.50", quantity=2, expires="2027-01-20 10:00 AM")
    assert "Saved **Box  Z** at $12.50 with 2 wins" in msg
    p = repo.find_product_by_name("box z")
    assert (p.fee_cents, p.per_person_limit, p.announced) == (1250, config.DEFAULT_LIMIT, 0)
    assert repo.count_available(p.id, T0) == 2
    logic.product_add(STAFF, "box z", "5")  # existing: only the fee changes
    assert repo.get_product(p.id).fee_cents == 500 and repo.count_available(p.id, T0) == 2
    with pytest.raises(NotAllowed, match="in the past"):
        logic.product_add(STAFF, "Old", "5", quantity=1, expires="2020-01-01 10:00")
    with pytest.raises(NotAllowed, match="Couldn't read that"):
        logic.product_add(STAFF, "Bad", "five")

    assert logic.product_edit(STAFF, p.id, limit=0, image_url="") == f"Updated product #{p.id}."
    assert repo.get_product(p.id).per_person_limit == 1
    with pytest.raises(NotAllowed, match="Nothing to change"):
        logic.product_edit(STAFF, p.id)
    with pytest.raises(NotAllowed, match="Product not found"):
        logic.product_edit(STAFF, 999, fee="1")

    repo.set_cart_qty(BUYER, p.id, 1)
    logic.product_remove(STAFF, p.id)
    assert repo.get_product(p.id).active == 0 and repo.cart_lines(BUYER) == []
    assert "No products." == logic.product_list()


def test_drop_rules(conn, clock):
    pid = product()
    assert [p.id for p in logic.drop_candidates()] == [pid]
    assert logic.drop_may_ping(clock["now"])
    logic.mark_dropped([pid], pinged=True, staff_id=STAFF)
    assert logic.drop_candidates() == []
    assert not logic.drop_may_ping(clock["now"] + 60)
    assert logic.drop_may_ping(clock["now"] + config.DROP_PING_COOLDOWN_MINUTES * 60)
    assert stock.take_dirty()


def test_give_credit(conn, clock):
    assert logic.give_credit(STAFF, BUYER, "5") == 500
    assert logic.give_credit(STAFF, BUYER, "-2.50") == 250
    with pytest.raises(NotAllowed):
        logic.give_credit(STAFF, BUYER, "lots")
