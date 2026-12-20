"""Messages the bot keeps up to date: order cards, queue cards, the stock card and info posts.

shared/ can't import buyer/ or staff/, so the card layouts are registered here by bot.py at start-up.
"""
import logging

import discord

from raffler.shared import db, perms, runtime, stock, threads
from raffler.shared.db import repo
from raffler.shared.db.models import Order
from raffler.shared.ui import jump

log = logging.getLogger("raffler.cards")

render_order_card = None   # set by bot.py to buyer.views.order_view
render_queue_card = None   # set by bot.py to staff.views.staff_view
render_stock_card = None   # set by bot.py to buyer.views.stock_view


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


async def refresh_queue_card(o: Order) -> None:
    o = repo.get_order(o.code)
    ch = channel_for("queue")
    if ch is not None:
        await _upsert(ch, o.queue_msg_id, render_queue_card(o), "queue_msg_id", o.code)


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
    o = repo.get_order(o.code)
    ch = channel_for("queue")
    if ch is None:
        return
    role = perms.staff_role(ch.guild)
    where = f" · [card]({jump(ch.id, o.queue_msg_id)})" if o.queue_msg_id else ""
    try:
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
