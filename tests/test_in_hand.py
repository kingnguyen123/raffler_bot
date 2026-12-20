"""In-hand items: products on hand that staff ship to the buyer's address."""
import pytest

import fake_discord as fd
from helpers import BUYER, STAFF, T0, product
from raffler.buyer import buttons as bb, logic as buyer_logic, modals as bm, views as bv
from raffler.shared import address, db, orders, threads
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND, IN_HAND_EXPIRES, RAFFLE
from raffler.shared.orders import NotAllowed
from raffler.staff import buttons as sb, importer, logic as staff_logic, modals as sm, views as sv
from test_flows import card_msg, click, press
from test_views import check

ADDR = address.pack("Alex Ng", "1 Main St", "Apt 2", "Austin", "TX 78701")


def cart(*items):
    for pid, qty in items:
        repo.set_cart_qty(BUYER, pid, qty)


def statuses(code):
    return sorted(w.status for w in repo.order_wins(code))


# ─── /product add ───

def test_product_add_in_hand(conn, clock):
    with pytest.raises(NotAllowed, match="quantity"):
        staff_logic.product_add(STAFF, "Plush", "30", in_hand=True)
    msg = staff_logic.product_add(STAFF, "Plush", "30", quantity=4, in_hand=True)
    assert "in-hand" in msg and "shipping included" in msg
    p = repo.find_product_by_name("Plush")
    assert p.kind == IN_HAND and p.fee_cents == 3000
    assert repo.count_available(p.id, T0) == 4
    # adding again (no in_hand flag needed) adds more units and never asks for an expiry
    staff_logic.product_add(STAFF, "Plush", "32", quantity=2)
    assert repo.count_available(p.id, T0) == 6 and repo.get_product(p.id).fee_cents == 3200
    rows = db.conn.execute("SELECT expires_at, email, source FROM wins WHERE product_id=?", (p.id,)).fetchall()
    assert len(rows) == 6 and {tuple(r) for r in rows} == {(IN_HAND_EXPIRES, None, "inhand")}


def test_in_hand_name_cant_reuse_a_raffle_product(conn, clock):
    product("Box A")
    with pytest.raises(NotAllowed, match="already a raffle product"):
        staff_logic.product_add(STAFF, "Box A", "30", quantity=1, in_hand=True)


def test_wins_import_skips_in_hand_products(conn, clock):
    product("Plush", kind=IN_HAND, wins=1)
    s = importer.import_wins("Email,Product,Completion time\na@x.com,Plush,12/31/2027 10:00 AM\n")
    assert s["added"] == 0 and s["bad"] == 1


def test_address_needs_the_main_parts():
    with pytest.raises(ValueError):
        address.pack("Alex", "", "", "Austin", "TX 78701")
    assert address.lines(ADDR) == "Alex Ng\n1 Main St\nApt 2\nAustin, TX 78701"
    assert address.lines(None) == "—"


# ─── in-hand only ───

def test_in_hand_order_ships_then_completes(conn, clock):
    pid = product("Plush", fee=3000, kind=IN_HAND, wins=3)
    cart((pid, 2))
    assert buyer_logic.needs_address(BUYER)
    order, problem = buyer_logic.checkout(BUYER, 1)
    assert order is None and "shipping address" in problem
    order, problem = buyer_logic.checkout(BUYER, 1, ADDR)
    assert problem is None and order.ship_address == ADDR and order.due_cents == 6000
    code = order.code
    assert orders.is_in_hand(code) and statuses(code) == ["reserved", "reserved"]

    orders.transition(code, "payment_sent", BUYER, paid_from="@alex")
    r = orders.transition(code, "verify", STAFF)
    assert r.order.status == "paid" and r.outcome is None and not repo.child_orders(code)
    with pytest.raises(NotAllowed, match="Mark shipped"):
        orders.transition(code, "send_login", STAFF)
    with pytest.raises(NotAllowed, match="tracking"):
        staff_logic.ship(STAFF, code, "  ")
    r = staff_logic.ship(STAFF, code, "USPS 9400 111")
    assert r.order.status == "shipped" and r.order.tracking == "USPS 9400 111" and r.order.shipped_at == T0
    assert statuses(code) == ["used", "used"]
    with pytest.raises(NotAllowed):
        orders.transition(code, "target_cancel", STAFF)
    assert staff_logic.complete(STAFF, code).order.status == "complete"
    assert all("address" not in (e.data or "") for e in repo.events_for_order(code))


def test_raffle_order_cant_be_shipped(conn, clock):
    pid = product()
    cart((pid, 1))
    order, _ = buyer_logic.checkout(BUYER, 1)
    orders.transition(order.code, "payment_sent", BUYER, paid_from="x")
    orders.transition(order.code, "verify", STAFF)
    with pytest.raises(NotAllowed, match="Only in-hand"):
        staff_logic.ship(STAFF, order.code, "1Z")


def test_cancel_puts_units_back(conn, clock):
    pid = product("Plush", kind=IN_HAND, wins=2)
    cart((pid, 2))
    order, _ = buyer_logic.checkout(BUYER, 1, ADDR)
    assert repo.count_available(pid, T0) == 0
    buyer_logic.cancel(BUYER, order.code)
    assert repo.count_available(pid, T0) == 2


# ─── mixed: one checkout, one payment, then split ───

def test_mixed_order_splits_when_paid(conn, clock):
    win = product("Box A", fee=1500)
    item = product("Plush", fee=3000, kind=IN_HAND, wins=2)
    cart((win, 1), (item, 1))
    order, problem = buyer_logic.checkout(BUYER, 1, ADDR)
    assert problem is None and order.due_cents == 4500 and repo.order_kinds(order.code) == {RAFFLE, IN_HAND}
    code = order.code

    orders.transition(code, "payment_sent", BUYER, paid_from="@alex")
    r = orders.transition(code, "verify", STAFF)
    assert r.outcome.startswith("split:")
    child = repo.get_order(r.outcome.split(":", 1)[1])

    parent = repo.get_order(code)
    assert (parent.total_cents, parent.due_cents, parent.ship_address) == (1500, 1500, None)
    assert repo.order_kinds(code) == {RAFFLE} and [w.status for w in repo.order_wins(code)] == ["sold"]
    assert (child.status, child.total_cents, child.due_cents, child.credit_used) == ("paid", 3000, 3000, 0)
    assert child.parent_code == code and child.ship_address == ADDR and child.paid_from == "@alex"
    assert orders.is_in_hand(child.code) and statuses(child.code) == ["sold"]
    assert repo.child_orders(code) == [child]

    # each part goes its own way
    assert orders.transition(code, "send_login", STAFF, accounts=1).order.status == "login_sent"
    assert staff_logic.ship(STAFF, child.code, "1Z999").order.status == "shipped"


def test_mixed_order_paid_with_credit_splits_at_checkout(conn, clock):
    win = product("Box A", fee=1500)
    item = product("Plush", fee=3000, kind=IN_HAND)
    repo.add_credit(BUYER, 5000)
    cart((win, 1), (item, 1))
    order, _ = buyer_logic.checkout(BUYER, 1, ADDR)
    assert order.status == "paid" and order.total_cents == 1500 and order.credit_used == 1500
    (child,) = repo.child_orders(order.code)
    assert (child.status, child.total_cents, child.credit_used, child.due_cents) == ("paid", 3000, 3000, 0)
    assert repo.get_credit(BUYER) == 500


def test_mixed_split_divides_cash_and_credit(conn, clock):
    win = product("Box A", fee=1500)
    item = product("Plush", fee=3000, kind=IN_HAND)
    repo.add_credit(BUYER, 2000)
    cart((win, 1), (item, 1))
    order, _ = buyer_logic.checkout(BUYER, 1, ADDR)
    assert (order.due_cents, order.credit_used) == (2500, 2000)
    orders.transition(order.code, "payment_sent", BUYER, paid_from="x")
    r = orders.transition(order.code, "verify", STAFF)
    parent, child = r.order, repo.child_orders(order.code)[0]
    assert parent.due_cents + child.due_cents == 2500 and parent.credit_used + child.credit_used == 2000
    assert parent.total_cents + child.total_cents == 4500
    assert min(parent.due_cents, parent.credit_used, child.due_cents, child.credit_used) >= 0


# ─── screens ───

async def test_in_hand_screens(conn, clock):
    win = product("Box A")
    item = product("Plush", fee=3000, kind=IN_HAND, wins=3)
    text = check(bv.store_view(BUYER))
    assert "price includes shipping" in text and "in hand" in text
    cart((win, 1), (item, 1))
    text = check(bv.cart_view(BUYER))
    assert "enter your address at checkout" in text and "retail yourself later" in text
    assert "📦" in check(bv.stock_view())

    order, _ = buyer_logic.checkout(BUYER, 1, ADDR)
    text = check(bv.order_view(order))
    assert "Ships to" in text and "1 Main St" in text
    orders.transition(order.code, "payment_sent", BUYER, paid_from="x")
    r = orders.transition(order.code, "verify", STAFF)
    child = repo.get_order(r.outcome.split(":", 1)[1])
    staff = check(sv.staff_view(child))
    assert "Ship to" in staff and "Austin, TX 78701" in staff and "Accounts" not in staff
    assert [i.split(":")[0] for i in fd.custom_ids(sv.staff_view(child))] == ["sship"]
    assert "packing your items" in check(bv.order_view(child))
    staff_logic.ship(STAFF, child.code, "1Z")
    assert [i.split(":")[0] for i in fd.custom_ids(sv.staff_view(child))] == ["sdone"]
    assert "`1Z`" in check(bv.order_view(child))
    assert "Ship to" not in check(sv.staff_view(r.order))  # the raffle part has no address now


# ─── on the fake server ───

async def test_checkout_asks_for_the_address_then_staff_ship(discord_env):
    pid = product("Plush", fee=3000, kind=IN_HAND, wins=2)
    await press(bb.h_add, click(discord_env.buyer, f"add:{pid}:0"))
    inter = await press(bb.h_checkout, click(discord_env.buyer, "checkout", fd.FakeMessage(discord_env.drops)))
    kind, kw = inter.last()
    assert kind == "modal" and isinstance(kw["modal"], bm.AddressModal)
    assert not repo.orders_for_user(BUYER)  # nothing happens until the form is sent

    modal = kw["modal"]
    for field, value in ((modal.name, "Alex Ng"), (modal.line1, "1 Main St"), (modal.line2, ""),
                         (modal.city, "Austin"), (modal.state_zip, "TX 78701")):
        field._value = value
    await modal.on_submit(click(discord_env.buyer, "", fd.FakeMessage(discord_env.drops)))
    (o,) = repo.orders_for_user(BUYER)
    assert address.unpack(o.ship_address)["city"] == "Austin" and o.order_msg_id

    # next time the form is filled in from the last order
    await press(bb.h_add, click(discord_env.buyer, f"add:{pid}:0"))
    inter = await press(bb.h_checkout, click(discord_env.buyer, "checkout", fd.FakeMessage(discord_env.drops)))
    assert inter.last()[1]["modal"].line1.default == "1 Main St"

    orders.transition(o.code, "payment_sent", BUYER, paid_from="x")
    orders.transition(o.code, "verify", STAFF)
    o = repo.get_order(o.code)
    queue_card = card_msg(discord_env.queue, o.queue_msg_id)
    inter = await press(sb.h_sship, click(discord_env.staff, f"sship:{o.code}", queue_card))
    modal = inter.last()[1]["modal"]
    assert isinstance(modal, sm.ShipModal)
    modal.tracking._value = "USPS 9400"
    await modal.on_submit(click(discord_env.staff, "", queue_card))
    assert repo.get_order(o.code).status == "shipped"
    thread = discord_env.my_orders.threads[0]
    assert "tracking `USPS 9400`" in thread.sent[-1].content

    await press(sb.h_sdone, click(discord_env.staff, f"sdone:{o.code}", queue_card))  # no form for in-hand
    assert repo.get_order(o.code).status == "complete"


async def test_verify_posts_the_shipping_card_of_a_mixed_order(discord_env):
    win = product("Box A")
    item = product("Plush", fee=3000, kind=IN_HAND)
    repo.set_cart_qty(BUYER, win, 1)
    repo.set_cart_qty(BUYER, item, 1)
    thread = await threads.get_or_create_thread(discord_env.buyer)
    order, _ = buyer_logic.checkout(BUYER, thread.id, ADDR)
    orders.transition(order.code, "payment_sent", BUYER, paid_from="x")
    await press(sb.h_sverify, click(discord_env.staff, f"sverify:{order.code}", fd.FakeMessage(discord_env.queue)))
    (child,) = repo.child_orders(order.code)
    child = repo.get_order(child.code)
    assert child.order_msg_id and child.queue_msg_id
    assert any("own card" in (m.content or "") for m in thread.sent)
