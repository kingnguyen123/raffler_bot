import json

import pytest

from raffler.shared import db
from raffler.shared.db import repo

NOW = 1_800_000_000


def add_product(name="Box A", fee=1500, limit=3, wins=3, expires=NOW + 9000):
    pid = repo.insert_product(name, fee, limit, NOW)
    for i in range(wins):
        repo.insert_win(pid, f"{name}-{i}@x.com", expires + i, "csv", NOW)
    return pid


def make_order(code="SH-TEST0001", user=42, status="awaiting_payment", pid=None, qty=1, fee=1500):
    repo.insert_order(code, user, 7, status, qty * fee, 0, qty * fee, NOW, NOW + 7200)
    if pid:
        repo.insert_order_item(code, pid, "Box A", fee, qty)


# ─── transactions ───

def test_transaction_rolls_back_everything(conn):
    with pytest.raises(RuntimeError):
        with db.transaction():
            repo.add_credit(1, 500)
            with db.transaction():  # inner joins the outer one
                repo.add_credit(1, 300)
            raise RuntimeError("bot stopped half way")
    assert repo.get_credit(1) == 0
    with db.transaction():
        repo.add_credit(1, 500)
    assert repo.get_credit(1) == 500


# ─── products and stock ───

def test_live_products_need_fee_stock_and_future_expiry(conn):
    a = add_product("Box A", wins=2)
    add_product("No fee", fee=-1)
    add_product("Expired", expires=NOW - 10)
    add_product("Empty", wins=0)
    live = repo.live_products(NOW)
    assert [p.id for p in live] == [a]
    assert live[0].stock == 2 and live[0].total == 2 and live[0].next_exp == NOW + 9000
    assert repo.get_live(a, NOW).stock == 2
    assert repo.live_products(NOW, query="box") and not repo.live_products(NOW, query="zzz")


def test_find_product_by_loose_name(conn):
    pid = add_product("Pokémon  TCG: Box A")
    assert repo.find_product_by_name("  pokémon tcg: box a ").id == pid
    repo.deactivate_product(pid)
    assert repo.find_product_by_name("Pokémon TCG: Box A") is None


def test_update_rejects_unknown_fields(conn):
    pid = add_product()
    repo.update_product(pid, fee_cents=999, per_person_limit=1)
    assert repo.get_product(pid).fee_cents == 999
    with pytest.raises(ValueError):
        repo.update_product(pid, **{"fee_cents=0; DROP TABLE products; --": 1})
    make_order()
    with pytest.raises(ValueError):
        repo.update_order("SH-TEST0001", stauts="paid")  # typo fails loudly
    with pytest.raises(ValueError):
        repo.update_product(pid, id=5)  # the key can't be changed


def test_duplicate_win_is_ignored(conn):
    pid = add_product(wins=0)
    assert repo.insert_win(pid, "a@x.com", NOW + 100, "csv", NOW) is True
    assert repo.insert_win(pid, "a@x.com", NOW + 100, "csv", NOW) is False
    assert repo.count_available(pid, NOW) == 1


# ─── wins ───

def test_allocate_soonest_first_and_release(conn):
    pid = add_product(wins=3)
    make_order(pid=pid, qty=2)
    assert repo.allocate("SH-TEST0001", pid, 2, "reserved", NOW) == 2
    wins = repo.order_wins("SH-TEST0001")
    assert [w.expires_at for w in wins] == [NOW + 9000, NOW + 9001]
    assert repo.count_available(pid, NOW) == 1
    assert repo.min_expiry("SH-TEST0001", "reserved") == NOW + 9000

    assert repo.release_wins("SH-TEST0001") == 2
    assert repo.count_available(pid, NOW) == 3
    assert repo.order_wins("SH-TEST0001") == []


def test_allocate_short_and_set_wins(conn):
    pid = add_product(wins=1)
    make_order(pid=pid, qty=2)
    assert repo.allocate("SH-TEST0001", pid, 2, "sold", NOW) == 1
    assert repo.set_wins("SH-TEST0001", ("sold",), "used") == 1
    assert [w.status for w in repo.order_wins("SH-TEST0001", ("used",))] == ["used"]


def test_find_win_for_import_prefers_bot_order(conn):
    pid = add_product(wins=0)
    repo.insert_win(pid, "A@x.com", NOW + 100, "csv", NOW)
    repo.insert_win(pid, "a@x.com", NOW + 200, "csv", NOW)
    make_order()
    repo.allocate("SH-TEST0001", pid, 1, "sold", NOW)  # takes the NOW+100 one
    w = repo.find_win_for_import("a@X.com", pid)
    assert w.order_code == "SH-TEST0001"
    assert repo.find_win_for_import("nobody@x.com") is None


# ─── orders ───

def test_orders_and_limits(conn):
    pid = add_product()
    make_order("SH-A", status="paid", pid=pid, qty=2)
    make_order("SH-B", status="expired", pid=pid, qty=5)
    make_order("SH-C", status="complete", pid=pid, qty=1)
    assert repo.user_holding(42, pid) == 3          # expired doesn't count
    assert repo.open_order_count(42) == 1           # complete isn't open
    assert repo.code_exists("SH-A") and not repo.code_exists("SH-Z")
    assert repo.get_order(" sh-a ").code == "SH-A"
    repo.update_order("SH-A", status="login_sent", login_deadline=NOW + 60)
    assert repo.get_order("SH-A").login_deadline == NOW + 60
    assert [i.qty for i in repo.order_items("SH-A")] == [2]
    assert len(repo.orders_for_user(42, limit=2)) == 2


def test_expired_holds(conn):
    make_order("SH-A")
    make_order("SH-B", status="paid")
    assert repo.expired_holds(NOW + 7199) == []
    assert [o.code for o in repo.expired_holds(NOW + 7201)] == ["SH-A"]


def test_sold_last_day(conn):
    pid = add_product()
    make_order("SH-A", status="paid", pid=pid, qty=2)
    make_order("SH-B", status="cancelled", pid=pid, qty=4)
    assert repo.sold_last_day(NOW + 100) == {pid: 2}
    assert repo.sold_last_day(NOW + 90_000) == {}


# ─── carts, credit, shops, settings, events ───

def test_cart(conn):
    a, b = add_product("Box A"), add_product("Box B")
    repo.set_cart_qty(42, a, 2)
    repo.set_cart_qty(42, b, 1)
    repo.set_cart_qty(42, a, 3)
    assert repo.cart_qty(42, a) == 3 and repo.cart_count(42) == 4
    assert [(l.name, l.qty) for l in repo.cart_lines(42)] == [("Box A", 3), ("Box B", 1)]
    repo.set_cart_qty(42, b, 0)
    assert repo.cart_count(42) == 3
    repo.remove_product_from_carts(a)
    assert repo.cart_lines(42) == []


def test_credit_and_shops(conn):
    assert repo.add_credit(42, 500) == 500
    assert repo.add_credit(42, -200) == 300
    repo.set_shop(42, 7)
    repo.set_shop(42, 8)
    assert repo.get_shop(42) == 8 and repo.all_shops() == {42: 8}


def test_settings_cache(conn):
    repo.set_setting("msg:store", 123)
    assert repo.get_setting("msg:store") == "123"
    repo.load_settings()  # as at the next start-up
    assert repo.get_setting("msg:store") == "123"
    assert repo.get_setting("missing", "x") == "x"


def test_events(conn, clock):
    repo.add_event(1, "SH-A", "verify", "payment_sent", "paid", {"note": "ok"})
    clock["now"] += 60
    repo.add_event(None, "SH-A", "expire")
    ev = repo.events_for_order("SH-A")
    assert [e.action for e in ev] == ["verify", "expire"]
    assert json.loads(ev[0].data) == {"note": "ok"} and ev[1].actor_id is None and ev[1].at == ev[0].at + 60
