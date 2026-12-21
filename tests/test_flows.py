"""The real buttons, modals, cards and router, clicked through on a fake server (Steps 10–12)."""
import asyncio



import fake_discord as fd
from helpers import BUYER, T0, product
from raffler import bot as bot_module
from raffler.buyer import buttons as bb, modals as bm
from raffler.shared import stock
from raffler.shared.db import repo
from raffler.staff import buttons as sb, modals as sm


def click(member, cid, message=None) -> fd.FakeInteraction:
    return fd.FakeInteraction(member, cid, message)


async def press(handler, inter):
    prefix, *args = inter.data["custom_id"].split(":")
    await handler(inter, args)
    return inter


async def checkout(env, qty=1, pid=None):
    pid = pid or product()
    for _ in range(qty):
        await press(bb.h_add, click(env.buyer, f"add:{pid}:0"))
    inter = await press(bb.h_checkout, click(env.buyer, "checkout", fd.FakeMessage(env.drops)))
    o = repo.orders_for_user(BUYER, 1)[0]
    return o, inter


def card_msg(channel, msg_id) -> fd.FakeMessage:
    return channel.messages[msg_id]


# ─── router ───

async def test_router_unknown_button_says_out_of_date(discord_env):
    b = bot_module.RafflerBot(sync=False)
    b.handlers = {**bb.HANDLERS, **sb.HANDLERS}
    inter = click(discord_env.buyer, "ancient_button:1", fd.FakeMessage(discord_env.drops))
    await b.route(inter)
    assert inter.last() == ("send", {"content": bot_module.OUT_OF_DATE, "view": None, "ephemeral": True})


async def test_router_turns_not_allowed_into_a_message(discord_env):
    b = bot_module.RafflerBot(sync=False)
    b.handlers = {**bb.HANDLERS, **sb.HANDLERS}
    inter = click(discord_env.buyer, "ordref:SH-NOPE", fd.FakeMessage(discord_env.drops))
    await b.route(inter)
    assert inter.texts() == "Order not found."


def test_prefixes_are_all_kept():
    old = {"nav", "browse", "clearf", "add", "cinc", "cdec", "crem", "cartempty", "checkout", "paym", "pay", "chg",
           "sent", "ordcancel", "placed", "repl", "refund", "order", "ordref", "browse_store", "alerts", "sverify",
           "sreject", "scancel", "slogin", "stcancel", "sbuyerfail", "srefunded", "sdone"}
    new = {"sship", "snext", "code", "spayswitch"}  # Mark shipped · Next order · Get sign-in code · Switch payments
    assert set(bb.HANDLERS) | set(sb.HANDLERS) == old | new
    assert not set(bb.HANDLERS) & set(sb.HANDLERS)


# ─── buyer ───

async def test_browse_is_private_and_creates_nothing(discord_env):
    pid = product()
    inter = await press(bb.h_browse_store, click(discord_env.buyer, "browse_store", fd.FakeMessage(discord_env.drops)))
    kind, kw = inter.last()
    assert kind == "send" and kw["ephemeral"] and "Hey Alex" in fd.view_text(kw["view"])
    shop = fd.FakeMessage(discord_env.drops)
    for cid, handler in ((f"nav:shop", bb.h_nav), (f"add:{pid}:0", bb.h_add), ("nav:cart", bb.h_nav),
                         (f"cinc:{pid}", bb.h_cinc), (f"cdec:{pid}", bb.h_cdec), ("nav:orders", bb.h_nav),
                         ("nav:help", bb.h_nav), (f"crem:{pid}", bb.h_crem), ("cartempty", bb.h_cartempty)):
        inter = await press(handler, click(discord_env.buyer, cid, shop))
        assert inter.last()[0] == "edit", cid
    assert discord_env.my_orders.threads == []


async def test_checkout_creates_one_thread_and_card(discord_env):
    o, inter = await checkout(discord_env, qty=2)
    [thread] = discord_env.my_orders.threads
    assert thread.name == "orders-alex-42" and thread.members == [BUYER]
    assert o.channel_id == thread.id and o.order_msg_id == thread.sent[0].id
    assert "Order placed" in fd.view_text(inter.last()[1]["view"])
    assert o.queue_msg_id == discord_env.queue.sent[0].id
    assert stock.take_dirty()
    # A second order goes to the same thread.
    o2, _ = await checkout(discord_env)
    assert o2.channel_id == thread.id and len(discord_env.my_orders.threads) == 1


async def test_double_click_checkout(discord_env):
    pid = product()
    await press(bb.h_add, click(discord_env.buyer, f"add:{pid}:0"))
    msg = fd.FakeMessage(discord_env.drops)
    a, b = click(discord_env.buyer, "checkout", msg), click(discord_env.buyer, "checkout", msg)
    await asyncio.gather(press(bb.h_checkout, a), press(bb.h_checkout, b))
    assert len(discord_env.my_orders.threads) == 1
    assert len(repo.orders_for_user(BUYER)) == 1


async def test_pay_and_verify_and_login_and_complete(manual_login, discord_env):
    o, _ = await checkout(discord_env)
    thread = discord_env.my_orders.threads[0]
    order_card = card_msg(thread, o.order_msg_id)
    queue_card = card_msg(discord_env.queue, o.queue_msg_id)

    inter = await press(bb.h_paym, click(discord_env.buyer, f"paym:{o.code}:venmo", order_card))
    assert inter.last()[0] == "edit" and "@kietcr321" in fd.view_text(order_card.view)
    await press(bb.h_chg, click(discord_env.buyer, f"chg:{o.code}", order_card))
    assert repo.get_order(o.code).pay_method is None
    await press(bb.h_paym, click(discord_env.buyer, f"pay:{o.code}:zelle", order_card))  # old alias

    inter = await press(bb.h_sent, click(discord_env.buyer, f"sent:{o.code}", order_card))
    kind, kw = inter.last()
    assert kind == "modal" and isinstance(kw["modal"], bm.PaidFromModal)
    modal = kw["modal"]
    modal.paid_from._value = "Alex N"
    await modal.on_submit(click(discord_env.buyer, "", order_card))
    assert repo.get_order(o.code).status == "payment_sent"
    assert "payment sent" in discord_env.queue.sent[-1].content and "Please verify" in discord_env.queue.sent[-1].content

    # Staff only.
    inter = await press(sb.h_sverify, click(discord_env.buyer, f"sverify:{o.code}", queue_card))
    assert inter.texts() == "Staff only." and repo.get_order(o.code).status == "payment_sent"
    await press(sb.h_sverify, click(discord_env.staff, f"sverify:{o.code}", queue_card))
    assert repo.get_order(o.code).status == "paid"
    assert "payment verified" in thread.sent[-1].content

    inter = await press(sb.h_slogin, click(discord_env.staff, f"slogin:{o.code}", queue_card))
    modal = inter.last()[1]["modal"]
    assert isinstance(modal, sm.LoginModal) and "account 1: boxa0@x.com" in modal.details.default.lower()
    modal.details._value = modal.details.default + "hunter2"
    await modal.on_submit(click(discord_env.staff, "", queue_card))
    assert repo.get_order(o.code).status == "login_sent"
    assert "hunter2" in fd.view_text(thread.sent[-1].view)  # the login card, in the buyer's thread
    assert all("hunter2" not in (e.data or "") for e in repo.events_for_order(o.code))

    inter = await press(bb.h_placed, click(discord_env.buyer, f"placed:{o.code}", order_card))
    modal = inter.last()[1]["modal"]
    modal.number._value = "T-555"
    await modal.on_submit(click(discord_env.buyer, "", order_card))
    assert repo.get_order(o.code).target_order == "T-555"

    inter = await press(sb.h_sdone, click(discord_env.staff, f"sdone:{o.code}", queue_card))
    modal = inter.last()[1]["modal"]
    assert isinstance(modal, sm.CompleteModal) and modal.number.default == "T-555"  # the buyer's number, filled in
    assert repo.get_order(o.code).status == "ordered"  # nothing changes until the form is sent
    modal.number._value = " T-556 "  # staff corrects it
    await modal.on_submit(click(discord_env.staff, "", queue_card))
    assert repo.get_order(o.code).status == "complete" and repo.get_order(o.code).target_order == "T-556"
    assert "all done" in thread.sent[-1].content and "T-556" in thread.sent[-1].content
    actions = [e.action for e in repo.events_for_order(o.code)]
    assert actions == ["checkout", "pay_method", "pay_method", "pay_method", "payment_sent", "verify",
                       "send_login", "placed", "complete"]


async def test_complete_unpaid_is_refused(discord_env):
    o, _ = await checkout(discord_env)
    queue_card = card_msg(discord_env.queue, o.queue_msg_id)
    inter = await press(sb.h_sdone, click(discord_env.staff, f"sdone:{o.code}", queue_card))
    assert inter.texts() == "This order can't be completed yet."
    assert repo.get_order(o.code).status == "awaiting_payment"


async def test_cancel_puts_wins_back(discord_env):
    pid = product(wins=2)
    o, _ = await checkout(discord_env, pid=pid)
    stock.take_dirty()
    thread = discord_env.my_orders.threads[0]
    await press(bb.h_ordcancel, click(discord_env.buyer, f"ordcancel:{o.code}", card_msg(thread, o.order_msg_id)))
    assert repo.get_order(o.code).status == "cancelled" and repo.count_available(pid, T0) == 2
    assert stock.take_dirty()


async def test_someone_elses_order(discord_env):
    o, _ = await checkout(discord_env)
    other = discord_env.guild.member(99, "Sam")
    inter = fd.FakeInteraction(other, f"ordcancel:{o.code}")
    try:
        await press(bb.h_ordcancel, inter)
    except Exception as e:  # the router turns this into a message
        assert str(e) == "That's not your order."
    assert repo.get_order(o.code).status == "awaiting_payment"


async def test_target_cancel_new_account_twice_then_refund(manual_login, discord_env):
    from raffler import config
    o, _ = await checkout(discord_env, pid=product(wins=6))
    queue_card = card_msg(discord_env.queue, o.queue_msg_id)
    thread = discord_env.my_orders.threads[0]
    order_card = card_msg(thread, o.order_msg_id)
    repo.update_order(o.code, status="login_sent")  # skip ahead
    repo.set_wins(o.code, ("reserved",), "sold")
    for _ in range(config.MAX_REPLACEMENTS):
        await press(sb.h_stcancel, click(discord_env.staff, f"stcancel:{o.code}", queue_card))
        assert repo.get_order(o.code).status == "target_cancelled"
        assert "Pick a **new account**" in thread.sent[-1].content
        await press(bb.h_repl, click(discord_env.buyer, f"repl:{o.code}", order_card))
        assert repo.get_order(o.code).status == "paid"
        assert "new account" in discord_env.queue.sent[-1].content
        repo.update_order(o.code, status="login_sent")
    await press(sb.h_stcancel, click(discord_env.staff, f"stcancel:{o.code}", queue_card))
    assert repo.get_order(o.code).status == "refund_requested"
    assert "replacements used up" in discord_env.queue.sent[-1].content
    await press(sb.h_srefunded, click(discord_env.staff, f"srefunded:{o.code}", queue_card))
    assert repo.get_order(o.code).status == "refunded"


async def test_buyer_fault_credit_used_next_time(manual_login, discord_env):
    o, _ = await checkout(discord_env)
    repo.update_order(o.code, status="ordered")
    queue_card = card_msg(discord_env.queue, o.queue_msg_id)
    await press(sb.h_sbuyerfail, click(discord_env.staff, f"sbuyerfail:{o.code}", queue_card))
    assert repo.get_credit(BUYER) == 1500
    o2, _ = await checkout(discord_env, pid=product("Box B"))
    assert (o2.credit_used, o2.due_cents, o2.status) == (1500, 0, "paid")
    assert "paid with store credit" in discord_env.queue.sent[-1].content


# ─── background loops ───

async def test_housekeeping_expires_unpaid(discord_env, clock):
    from raffler import config
    pid = product(wins=1, expires=T0 + 10**6)
    o, _ = await checkout(discord_env, pid=pid)
    clock["now"] += config.HOLD_MINUTES * 60 + 1
    await bot_module.housekeeping.coro()
    assert repo.get_order(o.code).status == "expired" and repo.count_available(pid, clock["now"]) == 1
    assert "hold ended" in discord_env.my_orders.threads[0].sent[-1].content


async def test_stock_card_redraws_only_when_dirty(discord_env):
    from raffler.shared import cards
    stock.take_dirty()
    assert not await cards.redraw_stock_if_dirty()
    stock.mark_dirty()
    stock.mark_dirty()
    assert await cards.redraw_stock_if_dirty()
    assert len(discord_env.drops.sent) == 1
    stock.mark_dirty()
    assert await cards.redraw_stock_if_dirty()
    assert len(discord_env.drops.sent) == 1 and len(discord_env.drops.edits) == 1  # edited, not re-posted


async def test_lost_card_is_reposted(discord_env):
    o, _ = await checkout(discord_env)
    thread = discord_env.my_orders.threads[0]
    thread.messages.clear()  # someone deleted the order card
    from raffler.shared import cards
    await cards.refresh_order_card(o)
    assert repo.get_order(o.code).order_msg_id == thread.sent[-1].id

