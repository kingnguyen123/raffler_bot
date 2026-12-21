"""The login is sent by the bot itself as soon as a raffle order is paid (config.AUTO_SEND_LOGIN)."""
import logging

import discord

import fake_discord as fd
from helpers import BUYER, product
from raffler.buyer import buttons as bb
from raffler.shared import threads
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND
from raffler.staff import buttons as sb, login
from test_flows import card_msg, checkout, click, press


def login_cards(thread):
    return [fd.view_text(m.view) for m in thread.sent if m.view and "Your login" in fd.view_text(m.view)]


async def pay_and_verify(env, pid=None, qty=1):
    o, _ = await checkout(env, qty=qty, pid=pid)
    repo.update_order(o.code, status="payment_sent")
    queue_card = card_msg(env.queue, o.queue_msg_id)
    await press(sb.h_sverify, click(env.staff, f"sverify:{o.code}", queue_card))
    return repo.get_order(o.code), env.my_orders.threads[0], queue_card


async def test_verify_sends_the_login_right_away(discord_env, caplog):
    caplog.set_level(logging.INFO)
    o, thread, queue_card = await pay_and_verify(discord_env, qty=2)
    assert o.status == "login_sent" and o.login_deadline
    (card,) = login_cards(thread)
    assert "Account 1: BoxA0@x.com" in card and "Account 2: BoxA1@x.com" in card
    assert any("here's your login" in (m.content or "") for m in thread.sent)
    assert "login sent automatically (2 accounts)" in discord_env.queue.sent[-1].content
    (event,) = [e for e in repo.events_for_order(o.code) if e.action == "send_login"]
    assert event.actor_id is None                                   # done by the bot
    assert "BoxA0@x.com" not in caplog.text and "by=bot" in caplog.text  # login text never logged

    # Staff pressing Send login afterwards gets a clear "no", and no second login is posted.
    inter = await press(sb.h_slogin, click(discord_env.staff, f"slogin:{o.code}", queue_card))
    assert "isn't waiting for a login" in inter.texts() and len(login_cards(thread)) == 1


async def test_sending_twice_posts_one_login(discord_env):
    o, thread, _ = await pay_and_verify(discord_env)
    assert await login.auto_send(o) is False
    assert len(login_cards(thread)) == 1


async def test_paid_with_store_credit_sends_the_login(discord_env):
    repo.add_credit(BUYER, 1500)
    o, _ = await checkout(discord_env)
    o = repo.get_order(o.code)
    assert (o.due_cents, o.status) == (0, "login_sent")
    assert len(login_cards(discord_env.my_orders.threads[0])) == 1
    assert any("sending the login now" in (m.content or "") for m in discord_env.queue.sent)


async def test_new_account_after_target_cancel_sends_the_new_login(discord_env):
    o, thread, queue_card = await pay_and_verify(discord_env, pid=product(wins=3))
    order_card = card_msg(thread, o.order_msg_id)
    await press(sb.h_stcancel, click(discord_env.staff, f"stcancel:{o.code}", queue_card))
    await press(bb.h_repl, click(discord_env.buyer, f"repl:{o.code}", order_card))
    assert repo.get_order(o.code).status == "login_sent"
    first, second = login_cards(thread)
    assert "BoxA0@x.com" in first and "BoxA0@x.com" not in second and "BoxA1@x.com" in second


async def test_in_hand_orders_wait_for_shipping_not_a_login(discord_env):
    from raffler.buyer import logic as buyer_logic
    from test_in_hand import ADDR

    repo.set_cart_qty(BUYER, product("Plush", kind=IN_HAND), 1)
    thread = await threads.get_or_create_thread(discord_env.buyer)
    o, _ = buyer_logic.checkout(BUYER, thread.id, ADDR)
    repo.update_order(o.code, status="payment_sent")
    await press(sb.h_sverify, click(discord_env.staff, f"sverify:{o.code}", fd.FakeMessage(discord_env.queue)))
    assert repo.get_order(o.code).status == "paid" and login_cards(thread) == []
    assert any("packing your items" in (m.content or "") for m in thread.sent)


async def test_mixed_order_raffle_part_gets_the_login(discord_env):
    from test_in_hand import ADDR

    win, item = product("Box A"), product("Plush", fee=3000, kind=IN_HAND)
    repo.set_cart_qty(BUYER, win, 1)
    repo.set_cart_qty(BUYER, item, 1)
    thread = await threads.get_or_create_thread(discord_env.buyer)
    from raffler.buyer import logic as buyer_logic
    o, _ = buyer_logic.checkout(BUYER, thread.id, ADDR)
    repo.update_order(o.code, status="payment_sent")
    await press(sb.h_sverify, click(discord_env.staff, f"sverify:{o.code}", fd.FakeMessage(discord_env.queue)))
    (child,) = repo.child_orders(o.code)
    assert repo.get_order(o.code).status == "login_sent" and repo.get_order(child.code).status == "paid"
    (card,) = login_cards(thread)
    assert "BoxA0@x.com" in card


async def test_account_without_email_is_left_to_staff(discord_env):
    o, thread, _ = await pay_and_verify(discord_env, pid=product(emails=False))
    assert o.status == "paid" and login_cards(thread) == []
    assert "couldn't send the login automatically" in discord_env.queue.sent[-1].content


async def test_discord_error_tells_staff(discord_env, monkeypatch):
    o, _ = await checkout(discord_env)
    repo.update_order(o.code, status="payment_sent")
    queue_card = card_msg(discord_env.queue, o.queue_msg_id)
    thread = discord_env.my_orders.threads[0]
    real_send = thread.send

    async def send(*a, **kw):  # Discord refuses only the login card
        if kw.get("view") is not None and "Your login" in fd.view_text(kw["view"]):
            raise discord.HTTPException(type("R", (), {"status": 500, "reason": "boom"})(), "boom")
        return await real_send(*a, **kw)

    monkeypatch.setattr(thread, "send", send)
    await press(sb.h_sverify, click(discord_env.staff, f"sverify:{o.code}", queue_card))
    assert repo.get_order(o.code).status == "login_sent"
    assert "Send it to them by hand" in discord_env.queue.sent[-1].content


async def test_turned_off_staff_send_it(manual_login, discord_env):
    o, thread, _ = await pay_and_verify(discord_env)
    assert o.status == "paid" and login_cards(thread) == []
    assert any("your login is coming next" in (m.content or "") for m in thread.sent)
