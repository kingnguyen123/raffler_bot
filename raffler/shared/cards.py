"""Messages the bot keeps up to date: order cards, queue posts, the stock card and info posts.

The order queue is a forum (#order-queue): each order gets its own post once the buyer says they paid,
tagged with what it needs next. Orders from before the forum keep their card in the old text channel
(ch:queue, renamed order-queue-old by /setup).

shared/ can't import buyer/ or staff/, so the card layouts are registered here by bot.py at start-up.
"""
import asyncio
import contextlib
import logging

import discord

from raffler import config
from raffler.shared import db, orders, perms, runtime, stock, threads
from raffler.shared.db import repo
from raffler.shared.db.models import Order
from raffler.shared.ui import jump

log = logging.getLogger("raffler.cards")

render_order_card = None   # set by bot.py to buyer.views.order_view
render_queue_card = None   # set by bot.py to staff.views.staff_view
render_stock_card = None   # set by bot.py to buyer.views.stock_view
render_queue_summary = None  # set by bot.py to staff.views.queue_summary_view
render_buyer_post = None     # set by bot.py to staff.views.buyer_post_view


def channel_for(key: str):
    """A channel saved by /setup (ch:<key> in settings), or None."""
    cid = repo.get_setting(f"ch:{key}")
    return runtime.client.get_channel(int(cid)) if cid else None


async def post_or_edit(key: str, channel, view, mentions=None):
    """Keep one live message per key (info pages, storefront, stock card)."""
    mid = repo.get_setting(f"msg:{key}")
    if mid:
        try:
            await channel.get_partial_message(int(mid)).edit(view=view)
            log.info("post_or_edit key=%s edited=%s", key, mid)
            return int(mid)
        except discord.NotFound:
            pass
        except discord.HTTPException as e:  # e.g. an old embed-style message: replace it
            log.warning("edit failed call=post_or_edit key=%s status=%s err=%s", key, e.status, e.text)
            try:
                await channel.get_partial_message(int(mid)).delete()
            except discord.HTTPException:
                pass
    msg = await channel.send(view=view, allowed_mentions=mentions or discord.AllowedMentions.none())
    with db.transaction():
        repo.set_setting(f"msg:{key}", msg.id)
    log.info("post_or_edit key=%s posted=%s", key, msg.id)
    return msg.id


async def _upsert(channel, msg_id, view, column: str, code: str, mentions=None):
    if msg_id:
        try:
            await channel.get_partial_message(msg_id).edit(view=view)
            return msg_id
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            log.warning("edit failed call=%s order=%s status=%s err=%s", column, code, e.status, e.text)
            return msg_id
    msg = await channel.send(view=view, allowed_mentions=mentions or discord.AllowedMentions.none())
    with db.transaction():
        repo.update_order(code, **{column: msg.id})
    return msg.id


async def refresh_order_card(o: Order) -> None:
    o = repo.get_order(o.code)
    ch = await threads.order_channel(o)
    await _upsert(ch, o.order_msg_id, render_order_card(o), "order_msg_id", o.code)


# ═════════════════════════ the queue forum ═════════════════════════
# One post per buyer: a header, then a staff card for each of their orders. The post's tags show every
# step their open orders wait on; it is archived when none are open and reopened by their next order.

# Most urgent first; Discord allows at most 5 tags on a post.
_TAG_ORDER = ["verify", "login", "ship", "refund", "tcancel", "waiting"]
_post_locks: dict[int, asyncio.Lock] = {}


def _tag(forum, key: str):
    tid = repo.get_setting(f"tag:{key}")
    return forum.get_tag(int(tid)) if tid else None


async def _buyer_title(user_id: int) -> str:
    """Post title: what staff type in the forum search – display name, @username and user id."""
    guild = runtime.client.get_guild(config.GUILD_ID)
    m = guild.get_member(user_id) if guild else None
    if m is None and guild is not None:
        with contextlib.suppress(discord.HTTPException):
            m = await guild.fetch_member(user_id)
    if m is None:
        return f"Buyer · {user_id}"
    username = getattr(m, "name", None)
    return " · ".join(x for x in (m.display_name, f"@{username}" if username else None, str(user_id)) if x)[:100]


async def _sync_post(thread, forum) -> None:
    """Tag a post with the steps of its open orders; archive it when none are open."""
    open_orders = [o for o in repo.orders_in_queue_thread(thread.id) if o.status not in orders.FINISHED_STATUSES]
    keys = {orders.queue_tag(o.status, orders.is_in_hand(o.code)) for o in open_orders}
    tags = [t for t in (_tag(forum, k) for k in _TAG_ORDER if k in keys) if t is not None][:5]
    if not open_orders:
        done = _tag(forum, "done")
        tags = [done] if done is not None else []
    await thread.edit(applied_tags=tags, archived=not open_orders)
    log.debug("queue post synced thread=%s open=%d tags=%s", thread.id, len(open_orders), sorted(keys))


async def _sync_queue_post(o: Order) -> None:
    """After a click edited a card in the post directly: update the post's tags too."""
    o = repo.get_order(o.code)
    stock.mark_dirty("queue_summary")
    forum = channel_for("queue_forum")
    thread = await threads.fetch_where(o.queue_thread_id) if o.queue_thread_id else None
    if forum is not None and thread is not None:
        await _sync_post(thread, forum)


async def _buyer_post(forum, user_id: int):
    """The buyer's post, reopened if archived, or a new one. Saved as qpost:<user_id>."""
    tid = repo.get_setting(f"qpost:{user_id}")
    thread = await threads.fetch_where(int(tid)) if tid else None
    if thread is not None:
        await threads.unarchive(thread)
        return thread
    title = await _buyer_title(user_id)
    made = await forum.create_thread(name=title, view=render_buyer_post(user_id, title),
                                     allowed_mentions=discord.AllowedMentions.none())
    with db.transaction():
        repo.set_setting(f"qpost:{user_id}", made.thread.id)
    log.info("queue post created user=%s thread=%s", user_id, made.thread.id)
    return made.thread


async def refresh_queue_card(o: Order) -> None:
    """Draw the order's staff card: in its buyer's forum post (made when needed), or in the old text channel."""
    o = repo.get_order(o.code)
    stock.mark_dirty("queue_summary")
    old = channel_for("queue")
    if o.queue_msg_id and not o.queue_thread_id and old is not None:  # an order from before the forum
        await _upsert(old, o.queue_msg_id, render_queue_card(o), "queue_msg_id", o.code)
        return
    forum = channel_for("queue_forum")
    if forum is None:  # /setup hasn't made the forum yet
        if old is not None:
            await _upsert(old, o.queue_msg_id, render_queue_card(o), "queue_msg_id", o.code)
        return
    if not o.queue_thread_id and o.status == "awaiting_payment":
        return  # unpaid orders don't reach the queue
    thread = await threads.fetch_where(o.queue_thread_id) if o.queue_thread_id else None
    if thread is None:
        async with _post_locks.setdefault(o.user_id, asyncio.Lock()):  # one post per buyer, even on a double click
            thread = await _buyer_post(forum, o.user_id)
    else:
        await threads.unarchive(thread)
    await _upsert(thread, o.queue_msg_id if o.queue_thread_id == thread.id else None, render_queue_card(o),
                  "queue_msg_id", o.code)
    if o.queue_thread_id != thread.id:
        with db.transaction():
            repo.update_order(o.code, queue_thread_id=thread.id)
    await _sync_post(thread, forum)


async def redraw_queue_summary_if_dirty(force: bool = False) -> bool:
    """Keep the pinned "Queue summary" post up to date. Called by the 10-second loop and /setup."""
    if not (stock.take_dirty("queue_summary") or force):
        return False
    forum = channel_for("queue_forum")
    if forum is None:
        return False
    tid, mid = repo.get_setting("thread:queue_summary"), repo.get_setting("msg:queue_summary")
    try:
        thread = await threads.fetch_where(int(tid)) if tid else None
        if thread is not None and mid:
            try:
                await threads.unarchive(thread)
                await thread.get_partial_message(int(mid)).edit(view=render_queue_summary())
                return True
            except discord.NotFound:
                pass
        made = await forum.create_thread(name="📊 Queue summary", view=render_queue_summary(),
                                         allowed_mentions=discord.AllowedMentions.none())
        with db.transaction():
            repo.set_setting("thread:queue_summary", made.thread.id)
            repo.set_setting("msg:queue_summary", made.message.id)
        log.info("queue summary posted thread=%s", made.thread.id)
        try:
            await made.thread.edit(pinned=True)
        except discord.HTTPException as e:
            log.warning("pin failed call=queue_summary status=%s err=%s", e.status, e.text)
        return True
    except discord.HTTPException as e:
        stock.mark_dirty("queue_summary")  # try again next time
        log.warning("edit failed call=queue_summary status=%s err=%s", e.status, e.text)
        return False


async def refresh_cards(o: Order) -> None:
    for fn in (refresh_order_card, refresh_queue_card):
        try:
            await fn(o)
        except discord.HTTPException as e:
            log.warning("edit failed call=%s order=%s status=%s err=%s", fn.__name__, o.code, e.status, e.text)


async def post_split_orders(o: Order) -> None:
    """After a mixed order is paid, its in-hand items become their own shipping order: post its cards."""
    for child in repo.child_orders(o.code):
        if child.order_msg_id:
            continue
        await refresh_cards(child)
        await ping_buyer(child, f"📦 your in-hand items now have their own card – we'll ship them and post the "
                                f"tracking number here. (Paid together with `{o.code}`.)")


async def ping_buyer(o: Order, text: str) -> None:
    """Card edits don't notify anyone, so send a one-line ping with a link to the card."""
    o = repo.get_order(o.code)
    try:
        ch = await threads.order_channel(o)
        where = f" · [view order]({jump(ch.id, o.order_msg_id)})" if o.order_msg_id else ""
        await ch.send(f"🔔 <@{o.user_id}> **{o.code}** · {text}{where}",
                      allowed_mentions=discord.AllowedMentions(users=True))
    except discord.HTTPException as e:
        log.warning("send failed call=ping_buyer order=%s status=%s err=%s", o.code, e.status, e.text)


async def ping_staff(o: Order, text: str) -> None:
    """A line in the order's queue post (or the old queue channel). The Staff role is mentioned only when
    the order waits on staff."""
    o = repo.get_order(o.code)
    ch = await threads.fetch_where(o.queue_thread_id) if o.queue_thread_id else None
    in_post = ch is not None
    if ch is None:
        ch = channel_for("queue")
    if ch is None:
        return
    role = perms.staff_role(ch.guild) if (o.status in orders.STAFF_ACTION_STATUSES or not in_post) else None
    where = f" · [card]({jump(ch.id, o.queue_msg_id)})" if o.queue_msg_id and not in_post else ""
    try:
        if in_post:
            await threads.unarchive(ch)
        await ch.send(f"🔔 {role.mention if role else 'Staff'} **{o.code}** · {text}{where}",
                      allowed_mentions=discord.AllowedMentions(roles=[role] if role else False))
    except discord.HTTPException as e:
        log.warning("send failed call=ping_staff order=%s status=%s err=%s", o.code, e.status, e.text)


async def after_change(inter: discord.Interaction, o: Order) -> None:
    """Answer the click by redrawing the card it came from, then sync the other card."""
    o = repo.get_order(o.code)
    mid = inter.message.id if inter.message else None
    done = inter.response.is_done()
    if mid and mid == o.order_msg_id and not done:
        await inter.response.edit_message(view=render_order_card(o))
        await _quietly(refresh_queue_card, o)
    elif mid and mid == o.queue_msg_id and not done:
        await inter.response.edit_message(view=render_queue_card(o))
        await _quietly(_sync_queue_post, o)
        await _quietly(refresh_order_card, o)
    else:
        if not done:
            await inter.response.send_message(f"Updated **{o.code}**.", ephemeral=True)
        await refresh_cards(o)


async def _quietly(fn, o: Order) -> None:
    try:
        await fn(o)
    except discord.HTTPException as e:
        log.warning("edit failed call=%s order=%s status=%s err=%s", fn.__name__, o.code, e.status, e.text)


async def redraw_stock_if_dirty(force: bool = False) -> bool:
    """Redraw the stock card if something changed stock. Called by the 10-second loop."""
    if not (stock.take_dirty() or force):
        return False
    ch = channel_for("drops")
    if ch is None:
        return False
    try:
        await post_or_edit("stock", ch, render_stock_card())
        return True
    except discord.HTTPException as e:
        stock.mark_dirty()  # try again next time
        log.warning("edit failed call=stock_card status=%s err=%s", e.status, e.text)
        return False
