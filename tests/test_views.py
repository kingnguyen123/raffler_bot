"""Step 8: every screen builds for every status, within Discord's limits, without a Discord connection."""
import pytest

import fake_discord as fd
from helpers import BUYER, T0, order_in, product
from raffler.buyer import views as bv
from raffler.shared import texts
from raffler.shared.db import repo
from raffler.shared.orders import S
from raffler.shared.ui import btn
from raffler.staff import views as sv

MAX_COMPONENTS = 40
MAX_TEXT = 4000


def check(view):
    """Builds the payload Discord would get, and checks the limits it enforces."""
    view.to_components()
    assert view.total_children_count <= MAX_COMPONENTS
    assert len(fd.view_text(view)) <= MAX_TEXT
    ids = fd.custom_ids(view)
    dupes = {i for i in ids if ids.count(i) > 1}
    assert not dupes, f"Discord rejects duplicate custom ids: {dupes}"
    return fd.view_text(view)


@pytest.mark.parametrize("status", [s.value for s in S])
async def test_order_and_queue_cards_every_status(conn, clock, status):
    code = order_in(status, product())
    o = repo.get_order(code)
    order_text = check(bv.order_view(o))
    queue_text = check(sv.staff_view(o))
    assert code in order_text and code in queue_text


async def test_order_card_buttons(conn, clock):
    code = order_in("awaiting_payment", product())
    repo.update_order(code, pay_method=None)
    ids = fd.custom_ids(bv.order_view(repo.get_order(code)))
    assert f"paym:{code}:venmo" in ids and f"ordcancel:{code}" in ids
    repo.update_order(code, pay_method="venmo")
    text = check(bv.order_view(repo.get_order(code)))
    assert "@kietcr321" in text and f"Put `{code}` in the note" in text


async def test_queue_card_buttons_by_status(conn, clock):
    pid = product()
    expect = {"payment_sent": ["sverify", "sreject", "scancel"], "paid": ["slogin"],
              "login_sent": ["sdone", "stcancel", "sbuyerfail"], "refund_requested": ["srefunded"],
              "awaiting_payment": ["scancel"], "complete": []}
    for i, (status, prefixes) in enumerate(expect.items()):
        code = order_in(status, pid, code=f"SH-Q{i}")
        ids = [c.split(":")[0] for c in fd.custom_ids(sv.staff_view(repo.get_order(code)))]
        assert ids == prefixes, status


async def test_buyer_screens(conn, clock):
    pids = [product(f"Box {i}", wins=3, expires=T0 + 1000 * (i + 1)) for i in range(7)]
    for pid in pids:
        repo.set_cart_qty(BUYER, pid, 1)  # more lines than fit as rows
    repo.add_credit(BUYER, 700)
    order_in("paid", pids[0])
    member = fd.FakeGuild().member(BUYER, "Alex")
    assert "Hey Alex" in check(bv.home_view(member))
    for page in range(3):
        check(bv.store_view(BUYER, page))
    assert "Results for “box 1”" in check(bv.store_view(BUYER, query="box 1"))
    cart = check(bv.cart_view(BUYER, "flash"))
    assert "Credit −$7.00" in cart and "Box 6" in cart
    assert "SH-TEST0001" in check(bv.orders_view(BUYER))
    check(bv.help_view(BUYER))
    assert "7 products" not in check(bv.stock_view())  # stock card lists products, not a count
    repo.clear_cart(BUYER)
    assert "It's empty" in check(bv.cart_view(BUYER))


async def test_empty_store_and_stock(conn, clock):
    assert "Sold out for now" in check(bv.store_view(BUYER))
    assert "Sold out for now" in check(bv.stock_view())


async def test_info_pages_and_login(conn, clock):
    for key in ("start_here", "buying_guide", "quick_answers", "store_policy", "buyer_tips", "storefront", "drops"):
        text = check(sv.info_view(key, btn("x", "alerts")))
        assert "shopping channel" not in text
    code = order_in("login_sent", product())
    assert "Account 1" in check(sv.login_view(repo.get_order(code), "Account 1: a@x.com\nPassword: pw", T0 + 60))
    assert texts.LAYOUT[3][1] == [("🎫┃my-orders", "orders", "Your private order threads")]
    assert all(key != "success" for _, chans, _ in texts.LAYOUT for _, key, _ in chans)


async def test_debug_history(conn, clock):
    from raffler.shared import orders
    code = order_in("payment_sent", product())
    orders.transition(code, "verify", 7)
    text = sv.events_text(code)
    assert "**verify** payment_sent → paid · <@7>" in text
    assert sv.events_text("SH-NONE") == "No history for `SH-NONE`."
