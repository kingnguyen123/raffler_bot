"""The #order-queue forum: one post per order, tagged with its step (Step 18)."""
import discord
import pytest

import fake_discord as fd
from helpers import BUYER, STAFF, order_in, product
from raffler import bot as bot_module
from raffler.shared import cards, orders
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND
from raffler.shared.orders import S
from raffler.staff import buttons as sb, setup as server_setup, views as sv
from test_flows import click, press


@pytest.fixture
def forum(discord_env, monkeypatch):
    f = fd.FakeForum(discord_env.guild, "order-queue", [(n, e) for _, n, e in orders.QUEUE_TAGS])
    repo.set_setting("ch:queue_forum", f.id)
    for (key, _, _), tag in zip(orders.QUEUE_TAGS, f.available_tags):
        repo.set_setting(f"tag:{key}", tag.id)
    monkeypatch.setattr(cards, "render_queue_summary", sv.queue_summary_view)
    monkeypatch.setattr(cards, "render_buyer_post", sv.buyer_post_view)
    discord_env.forum = f
    return f


def tag_names(thread):
    return [t.name for t in thread.applied_tags]


def post_of(forum, code):
    o = repo.get_order(code)
    return next(t for t in forum.threads if t.id == o.queue_thread_id)


def test_every_status_has_a_tag():
    keys = {k for k, _, _ in orders.QUEUE_TAGS}
    for s in S:
        assert orders.queue_tag(s.value) in keys
        assert orders.queue_tag(s.value, in_hand=True) in keys
    assert orders.queue_tag("paid") == "login" and orders.queue_tag("paid", True) == "ship"


async def test_unpaid_orders_get_no_post(forum, discord_env):
    code = order_in("awaiting_payment", product())
    await cards.refresh_queue_card(repo.get_order(code))
    assert forum.threads == [] and repo.get_order(code).queue_thread_id is None
    assert discord_env.queue.sent == []  # nor a card in the old channel


async def test_post_follows_the_order_to_done(manual_login, forum, discord_env):
    code = order_in("awaiting_payment", product())
    o = orders.transition(code, "payment_sent", BUYER, paid_from="@alex").order
    await cards.refresh_queue_card(o)
    post = post_of(forum, code)
    assert tag_names(post) == ["Verify payment"] and post.name == f"Alex · {BUYER}"
    assert "user id" in fd.view_text(post.sent[0].view)  # the buyer header, then the order's card
    await cards.ping_staff(o, "payment sent – please verify.")
    assert "please verify" in post.sent[-1].content and discord_env.queue.sent == []

    # staff press Verify on the post's card: the card and the tag both update
    card = post.messages[repo.get_order(code).queue_msg_id]
    await press(sb.h_sverify, click(discord_env.staff, f"sverify:{code}", card))
    assert tag_names(post) == ["Send login"] and "Send login" in fd.view_text(card.view)

    for action, data, tag in (("send_login", {"accounts": 1}, "Waiting on buyer"),
                              ("complete", {}, "Done")):
        o = orders.transition(code, action, STAFF, **data).order
        await cards.refresh_queue_card(o)
        assert tag_names(post) == [tag]
    assert post.archived and len(forum.threads) == 1  # same post all the way, archived when nothing is open


async def test_in_hand_order_is_tagged_ship(forum, discord_env):
    code = order_in("payment_sent", product("Plush", kind=IN_HAND))
    o = orders.transition(code, "verify", STAFF).order
    await cards.refresh_queue_card(o)
    assert tag_names(post_of(forum, code)) == ["Ship"]


async def test_old_order_keeps_its_card_in_the_old_channel(forum, discord_env):
    code = order_in("payment_sent", product())
    msg = await discord_env.queue.send(view=None)
    repo.update_order(code, queue_msg_id=msg.id)
    await cards.refresh_queue_card(repo.get_order(code))
    assert forum.threads == [] and msg.view is not None and msg in discord_env.queue.edits


async def test_ping_mentions_staff_only_when_needed(forum, discord_env, monkeypatch):
    role = type("Role", (), {"mention": "<@&99>", "id": 99})()
    monkeypatch.setattr(cards.perms, "staff_role", lambda guild: role)
    code = order_in("payment_sent", product())
    await cards.refresh_queue_card(repo.get_order(code))
    post = post_of(forum, code)
    await cards.ping_staff(repo.get_order(code), "please verify")
    assert post.sent[-1].content.startswith("🔔 <@&99>")
    o = orders.transition(code, "verify", STAFF).order
    o = orders.transition(code, "send_login", STAFF, accounts=1).order
    await cards.ping_staff(o, "fyi")
    assert post.sent[-1].content.startswith("🔔 Staff")


async def test_summary_post_is_made_once_and_kept_up_to_date(forum, discord_env):
    assert await cards.redraw_queue_summary_if_dirty(force=True)
    (summary,) = forum.threads
    assert summary.pinned and "Queue summary" in summary.name
    first = summary.sent[0]
    assert "🔎 **Verify payment** · 0" in fd.view_text(first.view)

    code = order_in("payment_sent", product())
    await cards.refresh_queue_card(repo.get_order(code))  # marks the summary dirty
    assert await cards.redraw_queue_summary_if_dirty()
    assert not await cards.redraw_queue_summary_if_dirty()  # nothing changed since
    text = fd.view_text(first.view)
    assert "🔎 **Verify payment** · 1" in text and "**1** order waiting on staff" in text
    assert len(forum.threads) == 2  # the summary was edited, not posted again


async def test_next_button_when_nothing_waits(forum, discord_env):
    inter = await press(sb.h_snext, click(discord_env.buyer, "snext"))
    assert inter.texts() == "Staff only."
    inter = await press(sb.h_snext, click(discord_env.staff, "snext"))
    assert "Nothing is waiting" in inter.texts()


async def test_next_picks_the_longest_wait(forum, discord_env, clock):
    pid = product(wins=5)
    first = order_in("payment_sent", pid, code="SH-FIRST")
    second = order_in("payment_sent", pid, code="SH-SECOND")
    repo.add_event(None, second, "payment_sent", "awaiting_payment", "payment_sent")
    clock["now"] += 60
    repo.add_event(None, first, "payment_sent", "awaiting_payment", "payment_sent")
    inter = await press(sb.h_snext, click(discord_env.staff, "snext"))
    kind, kw = inter.last()
    assert kind == "send" and kw["ephemeral"] and "SH-SECOND" in fd.view_text(kw["view"])


async def test_reminders_ping_once_per_step(forum, discord_env, clock):
    code = order_in("awaiting_payment", product())
    o = orders.transition(code, "payment_sent", BUYER, paid_from="x").order
    await cards.refresh_queue_card(o)
    post = post_of(forum, code)

    clock["now"] += 29 * 60
    await bot_module.remind_staff(clock["now"])
    assert not any("⏰" in (m.content or "") for m in post.sent)
    clock["now"] += 2 * 60
    await bot_module.remind_staff(clock["now"])
    assert "⏰ waiting 31 min – please verify the payment" in post.sent[-1].content
    await bot_module.remind_staff(clock["now"] + 3600)
    assert sum("⏰" in (m.content or "") for m in post.sent) == 1  # once per step

    orders.transition(code, "verify", STAFF)
    clock["now"] += 31 * 60
    await bot_module.remind_staff(clock["now"])
    assert "please send the login" in post.sent[-1].content


async def test_queue_command_lists_open_orders(forum, discord_env):
    assert sv.queue_list_text() == "No open orders. 🎉"
    code = order_in("payment_sent", product())
    await cards.refresh_queue_card(repo.get_order(code))
    text = sv.queue_list_text()
    assert code in text and "Verify payment" in text and str(repo.get_order(code).queue_thread_id) in text


async def test_setup_makes_the_forum_and_renames_the_old_queue(discord_env, monkeypatch):
    monkeypatch.setattr(discord, "TextChannel", fd.FakeChannel)
    staff = discord_env.guild.member(7, "Kiet")
    old = discord_env.queue
    await server_setup.setup_queue_forum(discord_env.guild, None, staff, staff, "Every order")
    (forum,) = discord_env.guild.forums
    assert old.name == server_setup.OLD_QUEUE_NAME and forum.name == server_setup.QUEUE_FORUM_NAME
    assert {t.name for t in forum.available_tags} == {n for _, n, _ in orders.QUEUE_TAGS}
    assert repo.get_setting("ch:queue_forum") == str(forum.id)
    tag_ids = {k: repo.get_setting(f"tag:{k}") for k, _, _ in orders.QUEUE_TAGS}

    await server_setup.setup_queue_forum(discord_env.guild, None, staff, staff, "Every order")  # run again
    assert len(discord_env.guild.forums) == 1 and len(forum.available_tags) == len(orders.QUEUE_TAGS)
    assert {k: repo.get_setting(f"tag:{k}") for k, _, _ in orders.QUEUE_TAGS} == tag_ids


async def test_one_post_per_buyer(forum, discord_env, clock):
    pid = product(wins=10)
    a = order_in("payment_sent", pid, code="SH-AAAA")
    b = order_in("paid", pid, code="SH-BBBB")
    other = order_in("payment_sent", pid, code="SH-OTHER", user=99)
    discord_env.guild.member(99, "Bao")
    for code in (a, b, other):
        await cards.refresh_queue_card(repo.get_order(code))
    post = post_of(forum, a)
    assert post_of(forum, b) is post and post_of(forum, other) is not post
    assert len(forum.threads) == 2 and post_of(forum, other).name == "Bao · 99"
    # every step the buyer's open orders wait on, most urgent first
    assert tag_names(post) == ["Verify payment", "Send login"]
    cards_in_post = [repo.get_order(c).queue_msg_id for c in (a, b)]
    assert all(m in post.messages for m in cards_in_post) and len(set(cards_in_post)) == 2

    # finishing one order keeps the post open; finishing both archives it
    orders.transition(a, "verify", STAFF)
    orders.transition(a, "send_login", STAFF, accounts=1)
    o = orders.transition(a, "complete", STAFF).order
    await cards.refresh_queue_card(o)
    assert tag_names(post) == ["Send login"] and not post.archived
    orders.transition(b, "send_login", STAFF, accounts=1)
    o = orders.transition(b, "complete", STAFF).order
    await cards.refresh_queue_card(o)
    assert tag_names(post) == ["Done"] and post.archived

    # the buyer's next order reopens the same post
    c = order_in("payment_sent", pid, code="SH-CCCC")
    await cards.refresh_queue_card(repo.get_order(c))
    assert post_of(forum, c) is post and not post.archived and tag_names(post) == ["Verify payment"]
    assert len(forum.threads) == 2
