"""Two sellers and payment switching (Step 19a). Handles here are made up."""
import pytest

import fake_discord as fd
from helpers import BUYER, STAFF, product
from raffler import config
from raffler.buyer import logic as buyer_logic, views as bv
from raffler.shared import address, db, orders, sellers
from raffler.shared.db import migrate, repo
from raffler.shared.db.models import IN_HAND
from raffler.shared.orders import NotAllowed
from raffler.staff import logic as staff_logic, views as sv


def store_events(action):
    """History rows that belong to no order (payment switches, handle edits)."""
    return db.conn.execute("SELECT actor_id, data FROM events WHERE order_code IS NULL AND action=?",
                           (action,)).fetchall()


SELLER_A = ("Kiet", {"paypal": "@a-paypal", "venmo": "@a-venmo", "zelle": "a@zelle.test", "cashapp": "$acash"})
SELLER_B = ("King", {"paypal": "@b-paypal", "venmo": "@b-venmo", "zelle": "b@zelle.test", "cashapp": ""})


@pytest.fixture
def two_sellers(monkeypatch, clock):
    """A fresh database whose sellers come from made-up SELLER_* settings, Kiet paid first."""
    monkeypatch.setattr(config, "SELLERS_FROM_ENV", [SELLER_A, SELLER_B])
    monkeypatch.setattr(config, "DEFAULT_SELLER", "Kiet")
    c = db.connect(":memory:")
    migrate.run(c)
    repo.load_settings()
    yield {s.name: s for s in repo.sellers()}
    c.close()


def buy(pid, qty=1, address_json=None):
    repo.set_cart_qty(BUYER, pid, qty)
    order, problem = buyer_logic.checkout(BUYER, 1, address_json)
    assert problem is None, problem
    return order


def test_sellers_come_from_env_once(two_sellers):
    kiet, king = two_sellers["Kiet"], two_sellers["King"]
    assert sellers.current() == kiet
    assert list(sellers.handles(king)) == ["paypal", "venmo", "zelle"]  # blank Cash App is hidden
    assert sellers.handles(kiet)["venmo"] == ("Venmo", "@a-venmo")


def test_switch_applies_to_new_orders_only(two_sellers, clock):
    kiet, king = two_sellers["Kiet"], two_sellers["King"]
    pid = product(wins=5)
    first = buy(pid)
    assert first.seller_id == kiet.id

    staff_logic.use_seller(STAFF, king.id)
    assert sellers.current() == king and sellers.since() == clock["now"]
    second = buy(pid)
    assert second.seller_id == king.id

    # each card shows its own seller's buttons and handles
    ids_first = fd.custom_ids(bv.order_view(first))
    ids_second = fd.custom_ids(bv.order_view(second))
    assert f"paym:{first.code}:cashapp" in ids_first and f"paym:{second.code}:cashapp" not in ids_second
    buyer_logic.choose_pay_method(BUYER, first.code, "venmo")
    buyer_logic.choose_pay_method(BUYER, second.code, "venmo")
    assert "@a-venmo" in fd.view_text(bv.order_view(repo.get_order(first.code)))
    assert "@b-venmo" in fd.view_text(bv.order_view(repo.get_order(second.code)))
    # King has no Cash App, so that choice is ignored
    buyer_logic.clear_pay_method(BUYER, second.code)
    assert buyer_logic.choose_pay_method(BUYER, second.code, "cashapp").pay_method is None

    assert "Pays to **Kiet**" in fd.view_text(sv.staff_view(first))
    assert "Pays to **King**" in fd.view_text(sv.staff_view(second))
    ((actor, data),) = store_events("payment_switch")
    assert '"from": "Kiet"' in data and '"to": "King"' in data and actor == STAFF


def test_switch_refusals(two_sellers):
    kiet, king = two_sellers["Kiet"], two_sellers["King"]
    with pytest.raises(NotAllowed, match="already go to"):
        staff_logic.use_seller(STAFF, kiet.id)
    with pytest.raises(NotAllowed, match="not found"):
        staff_logic.use_seller(STAFF, 999)
    repo.update_seller(king.id, paypal=None, venmo=None, zelle=None)
    with pytest.raises(NotAllowed, match="no payment handles"):
        staff_logic.use_seller(STAFF, king.id)


def test_edit_handles(two_sellers):
    king = two_sellers["King"]
    s = staff_logic.edit_seller(STAFF, king.id, venmo="  @new-venmo ", cashapp="$king", paypal="none")
    assert (s.venmo, s.cashapp, s.paypal) == ("@new-venmo", "$king", None)
    assert list(sellers.handles(s)) == ["venmo", "zelle", "cashapp"]
    with pytest.raises(NotAllowed, match="Nothing to change"):
        staff_logic.edit_seller(STAFF, king.id)
    with pytest.raises(NotAllowed, match="at least one payment method"):
        staff_logic.edit_seller(STAFF, king.id, venmo="none", zelle="none", cashapp="none")
    assert len(store_events("seller_edit")) == 1


def test_sales_since_the_switch(two_sellers, clock):
    kiet, king = two_sellers["Kiet"], two_sellers["King"]
    pid = product(fee=1500, wins=5)
    buy(pid)
    clock["now"] += 60
    staff_logic.use_seller(STAFF, king.id)
    clock["now"] += 60
    buy(pid, 2)
    assert repo.sales_since(king.id, sellers.since()) == (1, 3000)
    assert repo.sales_since(kiet.id, sellers.since()) == (0, 0)
    assert "1 order · $30.00" in fd.view_text(sv.queue_summary_view())


def test_split_shipping_order_keeps_the_seller(two_sellers):
    king = two_sellers["King"]
    staff_logic.use_seller(STAFF, king.id)
    repo.set_cart_qty(BUYER, product("Box A"), 1)
    o = buy(product("Plush", kind=IN_HAND), address_json=address.pack("A", "1 St", "", "Austin", "TX 1"))
    orders.transition(o.code, "payment_sent", BUYER, paid_from="x")
    r = orders.transition(o.code, "verify", STAFF)
    (child,) = repo.child_orders(o.code)
    assert r.order.seller_id == child.seller_id == king.id
