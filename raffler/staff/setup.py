"""/setup: build or refresh the server's roles, channels and info posts. It never deletes a channel."""
import logging

import discord

from raffler import config
from raffler.shared import cards, db, orders, texts, threads
from raffler.shared.db import repo
from raffler.shared.ui import G, ORANGE, P, btn
from raffler.staff import views

log = logging.getLogger("raffler.staff")
CATEGORY_LIMIT = 50  # Discord's limit of channels in one category
QUEUE_FORUM_NAME = "📋┃order-queue"
OLD_QUEUE_NAME = "📋┃order-queue-old"


async def get_or_create_role(guild: discord.Guild, name: str, **kwargs) -> discord.Role:
    role = discord.utils.get(guild.roles, name=name)
    if role is None:
        role = await guild.create_role(name=name, reason="Raffler setup", **kwargs)
        log.info("setup role created name=%s", name)
    return role


def _save(key: str, value) -> None:
    with db.transaction():
        repo.set_setting(key, value)


async def get_or_create_category(guild, key, name, overwrites) -> discord.CategoryChannel:
    cid = repo.get_setting(f"cat:{key}")
    cat = guild.get_channel(int(cid)) if cid else None
    if cat is None:
        cat = discord.utils.get(guild.categories, name=name)
    if cat is None:
        cat = await guild.create_category(name, overwrites=overwrites, reason="Raffler setup")
        log.info("setup category created key=%s", key)
    else:
        await cat.edit(overwrites=overwrites)
    _save(f"cat:{key}", cat.id)
    return cat


def _full(category: discord.CategoryChannel) -> bool:
    return len(category.channels) >= CATEGORY_LIMIT


async def get_or_create_channel(guild, key, name, category, overwrites, topic) -> discord.TextChannel:
    cid = repo.get_setting(f"ch:{key}")
    ch = guild.get_channel(int(cid)) if cid else None
    if ch is None:
        ch = discord.utils.get(category.text_channels, name=name)
    if ch is None:
        if _full(category):
            # e.g. the orders category still holds the old bot's shop channels: use a second category
            log.warning("setup category full key=%s category=%s channels=%d", key, category.id,
                        len(category.channels))
            category = await get_or_create_category(guild, f"{key}_more", f"{category.name} ➕", overwrites)
        ch = await guild.create_text_channel(name, category=category, overwrites=overwrites, topic=topic,
                                             reason="Raffler setup")
        log.info("setup channel created key=%s category=%s", key, category.id)
    else:
        if ch.category_id != category.id and _full(category):
            category = ch.category  # leave it where it is rather than move it into a full category
        await ch.edit(overwrites=overwrites, topic=topic, category=category)
    _save(f"ch:{key}", ch.id)
    return ch


async def run_setup(guild: discord.Guild) -> None:
    staff = await get_or_create_role(guild, config.STAFF_ROLE, colour=discord.Colour(ORANGE), hoist=True)
    await get_or_create_role(guild, config.ALERT_ROLE, mentionable=True)
    everyone, me = guild.default_role, guild.me
    bot_ow = discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True,
                                         read_message_history=True, manage_channels=True, mention_everyone=True)
    info_ow = {everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False,
                                                     create_public_threads=False, create_private_threads=False,
                                                     add_reactions=True, read_message_history=True),
               staff: discord.PermissionOverwrite(send_messages=True), me: bot_ow}
    open_ow = {everyone: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                     read_message_history=True), me: bot_ow}
    hidden_ow = {everyone: discord.PermissionOverwrite(view_channel=False),
                 staff: discord.PermissionOverwrite(view_channel=True, send_messages=True), me: bot_ow}
    # #my-orders: everyone sees it but only the bot posts at the top level. Each buyer's private thread
    # is visible to that buyer and to staff (Manage Threads sees every private thread).
    orders_ow = {
        everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False, send_messages_in_threads=True,
                                              create_public_threads=False, create_private_threads=False,
                                              read_message_history=True, attach_files=True),
        staff: discord.PermissionOverwrite(view_channel=True, manage_threads=True, send_messages_in_threads=True,
                                           read_message_history=True),
        me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True,
                                        read_message_history=True, manage_channels=True, mention_everyone=True,
                                        create_private_threads=True, manage_threads=True,
                                        send_messages_in_threads=True),
    }

    for i, (cat_name, channels, kind) in enumerate(texts.LAYOUT):
        cat_key = {"info": f"info{i}", "open": "community", "orders": "orders", "staff": "staff"}[kind]
        ow = {"info": info_ow, "open": open_ow, "orders": orders_ow, "staff": hidden_ow}[kind]
        cat = await get_or_create_category(guild, cat_key, cat_name, ow)
        for ch_name, key, topic in channels:
            if key == "queue":  # the order queue is a forum
                await setup_queue_forum(guild, cat, staff, me, topic)
                continue
            if kind in ("staff", "orders"):
                ch_ow = ow
            elif kind == "info" or key in texts.READ_ONLY_IN_OPEN:
                ch_ow = info_ow
            else:
                ch_ow = open_ow
            await get_or_create_channel(guild, key, ch_name, cat, ch_ow, topic)

    alerts_btn = btn("Drop alerts on / off", "alerts", P, "🔔")
    for key in ("start_here", "buying_guide", "quick_answers", "store_policy", "buyer_tips"):
        await cards.post_or_edit(key, cards.channel_for(key), views.info_view(key, alerts_btn if key == "start_here"
                                                                                else None))
    await cards.post_or_edit("storefront", cards.channel_for("storefront"),
                             views.info_view("storefront", btn("Browse store", "browse_store", G, "🛍️")))
    await cards.post_or_edit("drops_intro", cards.channel_for("drops"), views.info_view("drops", alerts_btn))
    await cards.redraw_stock_if_dirty(force=True)
    await cards.redraw_queue_summary_if_dirty(force=True)
    added = await threads.add_staff_to_all()
    log.info("setup done guild=%s staff_added_to=%d", guild.id, added)


async def setup_queue_forum(guild, category, staff, me, topic) -> None:
    """#order-queue as a forum with one tag per step. An old text queue is kept (renamed) for old cards."""
    old = cards.channel_for("queue")
    if isinstance(old, discord.TextChannel) and old.name != OLD_QUEUE_NAME:
        await old.edit(name=OLD_QUEUE_NAME, topic="Order cards from before the forum – new orders are in the forum")
        log.info("setup old queue renamed channel=%s", old.id)
    ow = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        # staff talk inside posts; only the bot starts posts
        staff: discord.PermissionOverwrite(view_channel=True, send_messages=False, send_messages_in_threads=True,
                                           read_message_history=True, manage_threads=True),
        me: discord.PermissionOverwrite(view_channel=True, send_messages=True, send_messages_in_threads=True,
                                        create_public_threads=True, manage_threads=True, embed_links=True,
                                        read_message_history=True, manage_channels=True, mention_everyone=True),
    }
    cid = repo.get_setting("ch:queue_forum")
    forum = guild.get_channel(int(cid)) if cid else None
    if forum is None:
        forum = discord.utils.get(guild.forums, name=QUEUE_FORUM_NAME)
    try:
        if forum is None:
            forum = await guild.create_forum(
                QUEUE_FORUM_NAME, category=category, overwrites=ow, topic=topic, reason="Raffler setup",
                available_tags=[discord.ForumTag(name=name, emoji=emoji) for _, name, emoji in orders.QUEUE_TAGS])
            log.info("setup forum created channel=%s", forum.id)
        else:
            forum = await forum.edit(overwrites=ow, category=category, topic=topic) or forum
        have = {t.name for t in forum.available_tags}
        missing = [discord.ForumTag(name=name, emoji=emoji) for _, name, emoji in orders.QUEUE_TAGS if name not in have]
        if missing:
            forum = await forum.edit(available_tags=[*forum.available_tags, *missing]) or forum
    except discord.Forbidden:
        raise
    except discord.HTTPException as e:  # e.g. this server can't have forums: keep a text queue instead
        log.warning("setup forum failed status=%s err=%s, using a text channel", e.status, e.text)
        if old is None:
            await get_or_create_channel(guild, "queue", QUEUE_FORUM_NAME, category,
                                        {k: v for k, v in ow.items() if k is not staff}
                                        | {staff: discord.PermissionOverwrite(view_channel=True, send_messages=True)},
                                        topic)
        return
    by_name = {t.name: t for t in forum.available_tags}
    with db.transaction():
        repo.set_setting("ch:queue_forum", forum.id)
        for key, name, _ in orders.QUEUE_TAGS:
            if name in by_name:
                repo.set_setting(f"tag:{key}", by_name[name].id)
