"""Switching payments, clicked through with the real buttons and commands on a fake server.

Sellers and handles here are made up, so these tests never depend on your .env:
  Kiet: PayPal, Venmo, Zelle, Cash App      King: PayPal, Venmo, Zelle (no Cash App)
"""
import pytest

import fake_discord as fd
from helpers import product
from raffler import config
from raffler.buyer import buttons as bb, modals as bm, views as bv
from raffler.shared import sellers
from raffler.shared.orders import NotAllowed
from raffler.shared.db import repo
from raffler.staff import buttons as sb, commands as sc, views as sv
from test_flows import card_msg, click, press
from test_sellers import SELLER_A, SELLER_B, store_events


@pytest.fixture
def made_up_sellers(monkeypatch):
    monkeypatch.setattr(config, "SELLERS_FROM_ENV", [SELLER_A, SELLER_B])
    monkeypatch.setattr(config, "DEFAULT_SELLER", "Kiet")


@pytest.fixture
def env(made_up_sellers, discord_env):
    """The fake server, with its database built AFTER the made-up sellers are in place."""
    assert [s.name for s in repo.sellers()] == ["Kiet", "King"]
    assert sellers.handles(repo.seller_by_name("Kiet"))["venmo"][1] == "@a-venmo"  # not your real handle
    discord_env.buyer2 = discord_env.guild.member(43, "Bao")
    return discord_env


async def checkout_as(env, member, pid):
    await press(bb.h_add, click(member, f"add:{pid}:0"))
    await press(bb.h_checkout, click(member, "checkout", fd.FakeMessage(env.drops)))
    o = repo.orders_for_user(member.id, 1)[0]
    thread = next(t for t in env.my_orders.threads if str(member.id) in t.name)
    return o, card_msg(thread, o.order_msg_id)


async def pick_and_pay(env, member, o, card, method, paid_from):
    await press(bb.h_paym, click(member, f"paym:{o.code}:{method}", card))
    shown = fd.view_text(card.view)  # what the buyer reads before sending money
    inter = await press(bb.h_sent, click(member, f"sent:{o.code}", card))
    modal = inter.last()[1]["modal"]
    assert isinstance(modal, bm.PaidFromModal)
    modal.paid_from._value = paid_from
    await modal.on_submit(click(member, "", card))
    return repo.get_order(o.code), shown


async def press_switch(env, who, seller_name):
    summary = fd.FakeMessage(env.queue, view=sv.queue_summary_view())
    target = repo.seller_by_name(seller_name)
    inter = await press(sb.h_spayswitch, click(who, f"spayswitch:{target.id}", summary))
    return inter, summary


async def test_switch_in_the_middle_of_two_buyers(env):
    pid = product(wins=10)

    # 1. Alex checks out while Kiet is getting paid
    o1, card1 = await checkout_as(env, env.buyer, pid)
    assert o1.seller_id == repo.seller_by_name("Kiet").id

    # 2. Staff press "Switch to King" on the queue summary
    inter, summary = await press_switch(env, env.staff, "King")
    assert sellers.current().name == "King"
    assert "Payments go to: King" in fd.view_text(summary.view) and "Switch to Kiet" in fd.view_text(summary.view)
    assert "New orders now pay **King**" in inter.texts()

    # 3. Alex picks Venmo AFTER the switch: still Kiet's Venmo, because the order was placed before it
    o1, shown = await pick_and_pay(env, env.buyer, o1, card1, "venmo", "@alex")
    assert "@a-venmo" in shown and "@b-venmo" not in shown
    assert o1.status == "payment_sent" and o1.pay_method == "venmo"

    # 4. Bao checks out after the switch: King's handles, and no Cash App button (King has none)
    o2, card2 = await checkout_as(env, env.buyer2, pid)
    assert o2.seller_id == repo.seller_by_name("King").id
    ids = fd.custom_ids(card2.view)
    assert f"paym:{o2.code}:venmo" in ids and f"paym:{o2.code}:cashapp" not in ids
    await press(bb.h_paym, click(env.buyer2, f"paym:{o2.code}:venmo", card2))
    assert "@b-venmo" in fd.view_text(card2.view) and "@a-venmo" not in fd.view_text(card2.view)

    # 5. The staff cards say whose account to check
    assert "Pays to **Kiet**" in fd.view_text(sv.staff_view(o1))
    assert "Pays to **King**" in fd.view_text(sv.staff_view(o2))


async def test_old_cashapp_button_does_nothing_for_king(env):
    """A Cash App button left on screen from before can't pick a method the order's seller doesn't have."""
    await press_switch(env, env.staff, "King")
    o, card = await checkout_as(env, env.buyer, product())
    await press(bb.h_paym, click(env.buyer, f"paym:{o.code}:cashapp", card))
    assert repo.get_order(o.code).pay_method is None
    inter = await press(bb.h_sent, click(env.buyer, f"sent:{o.code}", card))  # "I've sent" without a method
    assert repo.get_order(o.code).status == "awaiting_payment" and inter.last()[0] != "modal"


async def test_only_staff_can_switch(env):
    inter, summary = await press_switch(env, env.buyer, "King")
    assert inter.texts() == "Staff only." and sellers.current().name == "Kiet"
    inter = click(env.buyer, "")
    await sc.payment_use.callback(inter, seller=repo.seller_by_name("King").id)
    assert inter.texts() == "Staff only." and sellers.current().name == "Kiet"
    assert store_events("payment_switch") == []


async def test_switch_with_the_command_and_back(env, clock):
    kiet, king = repo.seller_by_name("Kiet"), repo.seller_by_name("King")
    inter = click(env.staff, "")
    await sc.payment_use.callback(inter, seller=king.id)
    assert "New orders now pay **King**" in inter.texts() and sellers.current() == king

    with pytest.raises(NotAllowed, match="already go to"):  # the bot's error handler shows this to staff
        await sc.payment_use.callback(click(env.staff, ""), seller=king.id)

    clock["now"] += 60
    await press_switch(env, env.staff, "Kiet")
    assert sellers.current() == kiet and len(store_events("payment_switch")) == 2

    inter = click(env.staff, "")
    await sc.payment_list.callback(inter)
    assert "**Kiet** · ✅ **getting paid now**" in inter.texts() and "@b-paypal" in inter.texts()


async def test_switching_back_and_forth_many_times(env, clock):
    """Every order keeps whoever was getting paid at the moment it was placed."""
    pid = product(wins=20, limit=20)
    expected = {}
    for i in range(10):
        name = "King" if i % 2 == 0 else "Kiet"
        clock["now"] += 60
        await press_switch(env, env.staff, name)
        clock["now"] += 60
        o, _ = await checkout_as(env, env.buyer, pid)
        expected[o.code] = name
    for code, name in expected.items():
        assert repo.get_seller(repo.get_order(code).seller_id).name == name
    assert len(store_events("payment_switch")) == 10
    # the summary counts only orders since the last switch
    assert "1 order · $15.00" in fd.view_text(sv.queue_summary_view())


async def test_editing_a_handle_shows_on_new_and_unpaid_orders(env):
    """/payment edit fixes a handle right away – also on cards of orders not paid yet."""
    await press_switch(env, env.staff, "King")
    o, card = await checkout_as(env, env.buyer, product())
    await press(bb.h_paym, click(env.buyer, f"paym:{o.code}:venmo", card))
    inter = click(env.staff, "")
    await sc.payment_edit.callback(inter, seller=repo.seller_by_name("King").id, venmo="@b-venmo-fixed")
    assert "Saved **King**" in inter.texts()
    assert "@b-venmo-fixed" in fd.view_text(bv.order_view(repo.get_order(o.code)))


async def test_summary_offers_only_the_other_seller(env):
    view = sv.queue_summary_view()
    text = fd.view_text(view)
    king = repo.seller_by_name("King")
    assert "Payments go to: Kiet" in text and "@a-paypal" in text
    assert fd.custom_ids(view).count(f"spayswitch:{king.id}") == 1 and "Switch to Kiet" not in text
