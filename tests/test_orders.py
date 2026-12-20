import pytest

from helpers import BUYER, STAFF, T0, order_in, product, snapshot, win_statuses
from raffler import config
from raffler.shared import orders
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND
from raffler.shared.orders import S, TRANSITIONS, NotAllowed

DATA = {"payment_sent": {"paid_from": "@buyer"}, "placed": {"number": "T-100"},
        "shipped": {"number": "T-100", "tracking": "1Z"}, "ship": {"tracking": "9400"}}


@pytest.mark.parametrize("action", sorted(TRANSITIONS))
@pytest.mark.parametrize("status", [s.value for s in S])
def test_every_action_from_every_status(conn, clock, action, status):
    pid = product(kind=IN_HAND) if action == "ship" else product()
    code = order_in(status, pid)
    before = snapshot(code)
    allowed = status in TRANSITIONS[action][0]
    if allowed:
        r = orders.transition(code, action, STAFF, **DATA.get(action, {}))
        assert r.before == status
        assert r.order.status != status or action == "placed"  # placed from ordered corrects the number
        assert len(repo.events_for_order(code)) == before[3] + 1
        ev = repo.events_for_order(code)[-1]
        assert (ev.action, ev.from_status, ev.to_status, ev.actor_id) == (action, status, r.order.status, STAFF)
    else:
        with pytest.raises(NotAllowed):
            orders.transition(code, action, STAFF, **DATA.get(action, {}))
        assert snapshot(code) == before


def test_unknown_order(conn):
    with pytest.raises(NotAllowed, match="Order not found"):
        orders.transition("SH-NOPE", "verify", STAFF)


def test_complete_unpaid_is_refused(conn, clock):
    code = order_in("awaiting_payment", product())
    with pytest.raises(NotAllowed, match="This order can't be completed yet."):
        orders.transition(code, "complete", STAFF)
    assert win_statuses(code) == ["reserved"]


# ─── side effects of each allowed move ───

def test_payment_flow(conn, clock):
    code = order_in("awaiting_payment", product(), qty=2)
    o = orders.transition(code, "payment_sent", BUYER, paid_from="@me").order
    assert o.status == "payment_sent" and o.paid_from == "@me"
    o = orders.transition(code, "reject", STAFF).order
    assert o.status == "awaiting_payment" and win_statuses(code) == ["reserved", "reserved"]
    orders.transition(code, "payment_sent", BUYER, paid_from="@me")
    o = orders.transition(code, "verify", STAFF).order
    assert o.status == "paid" and win_statuses(code) == ["sold", "sold"]


def test_send_login_deadline(conn, clock):
    pid = product(expires=T0 + 600)  # expires before the login window ends
    code = order_in("paid", pid)
    o = orders.transition(code, "send_login", STAFF, accounts=1).order
    assert o.login_deadline == T0 + 600
    code2 = order_in("paid", product("Box B", expires=T0 + 10**6), code="SH-TEST0002")
    assert orders.transition(code2, "send_login", STAFF).order.login_deadline == \
        T0 + config.LOGIN_WINDOW_MINUTES * 60


def test_placed_shipped_complete(conn, clock):
    code = order_in("login_sent", product())
    o = orders.transition(code, "placed", BUYER, number="T-1").order
    assert o.status == "ordered" and o.target_order == "T-1" and win_statuses(code) == ["used"]
    o = orders.transition(code, "placed", BUYER, number="T-2").order  # corrected
    assert o.target_order == "T-2"
    o = orders.transition(code, "shipped", None, number="", tracking="1Z").order
    assert o.status == "shipped" and o.target_order == "T-2" and o.tracking == "1Z"
    o = orders.transition(code, "complete", STAFF).order
    assert o.status == "complete" and o.tracking == "1Z"


def test_target_cancel_choose_then_refund(conn, clock):
    pid = product(wins=5)
    code = order_in("login_sent", pid)
    for i in range(config.MAX_REPLACEMENTS):
        r = orders.transition(code, "target_cancel", STAFF)
        assert r.outcome == "choose" and r.order.status == "target_cancelled"
        o = orders.transition(code, "new_account", BUYER).order
        assert o.status == "paid" and o.replacements == i + 1 and o.target_order is None
        assert win_statuses(code).count("sold") == 1
        orders.transition(code, "send_login", STAFF)
    r = orders.transition(code, "target_cancel", STAFF)
    assert r.outcome == "refund" and r.order.status == "refund_requested"
    assert "sold" not in win_statuses(code)


def test_new_account_short_changes_nothing(conn, clock):
    pid = product(wins=1)
    code = order_in("target_cancelled", pid)  # its one win is already used up
    before = snapshot(code)
    with pytest.raises(NotAllowed, match="No replacement accounts left for \\*\\*Box A\\*\\*"):
        orders.transition(code, "new_account", BUYER)
    assert snapshot(code) == before


def test_buyer_fault_gives_credit(conn, clock):
    code = order_in("ordered", product(), qty=2, credit_used=500)
    o = orders.transition(code, "buyer_fault", STAFF).order
    assert o.status == "credited" and win_statuses(code) == ["cancelled", "cancelled"]
    assert repo.get_credit(BUYER) == o.due_cents + 500 == 3000


def test_refunded_returns_used_credit(conn, clock):
    code = order_in("refund_requested", product(), credit_used=400)
    orders.transition(code, "refunded", STAFF)
    assert repo.get_credit(BUYER) == 400


@pytest.mark.parametrize("action,status", [("cancel", "awaiting_payment"), ("cancel", "payment_sent"),
                                           ("expire", "awaiting_payment")])
def test_cancel_and_expire_release(conn, clock, action, status):
    pid = product(wins=3)
    code = order_in(status, pid, qty=2, credit_used=300)
    o = orders.transition(code, action, None).order
    assert o.status == ("cancelled" if action == "cancel" else "expired")
    assert repo.order_wins(code) == [] and repo.count_available(pid, T0) == 3
    assert repo.get_credit(BUYER) == 300


def test_crash_in_side_effect_rolls_back(conn, clock, monkeypatch):
    """Stopping the bot in the middle of Verify payment never leaves it paid with reserved wins."""
    code = order_in("payment_sent", product())
    before = snapshot(code)

    def half_done(o, target, data):
        repo.set_wins(o.code, ("reserved",), "sold")
        raise RuntimeError("bot stopped")

    monkeypatch.setitem(orders._EFFECTS, "verify", half_done)
    with pytest.raises(RuntimeError):
        orders.transition(code, "verify", STAFF)
    assert snapshot(code) == before


def test_passwords_never_reach_events(conn, clock):
    code = order_in("paid", product())
    orders.transition(code, "send_login", STAFF, accounts=1, login_details="pw123", password="x")
    assert "pw123" not in (repo.events_for_order(code)[-1].data or "")


# ─── creating an order ───

def test_create_order(conn, clock):
    pid = product(wins=3)
    repo.add_credit(BUYER, 1000)
    repo.set_cart_qty(BUYER, pid, 2)
    o = orders.create_order(BUYER, 5, repo.cart_lines(BUYER), T0)
    assert o.code.startswith("SH-") and len(o.code) == 11
    assert (o.status, o.total_cents, o.credit_used, o.due_cents) == ("awaiting_payment", 3000, 1000, 2000)
    assert o.hold_until == T0 + config.HOLD_MINUTES * 60
    assert repo.get_credit(BUYER) == 0 and win_statuses(o.code) == ["reserved", "reserved"]
    assert [e.action for e in repo.events_for_order(o.code)] == ["checkout"]
