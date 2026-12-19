"""/setup: build or refresh the server's roles, channels and info posts. It never deletes a channel."""
import logging

import discord

from raffler import config
from raffler.shared import cards, db, texts
from raffler.shared.db import repo
from raffler.shared.ui import G, ORANGE, P, btn
from raffler.staff import views

log = logging.getLogger("raffler.staff")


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


async def get_or_create_channel(guild, key, name, category, overwrites, topic) -> discord.TextChannel:
    cid = repo.get_setting(f"ch:{key}")
    ch = guild.get_channel(int(cid)) if cid else None
    if ch is None:
        ch = discord.utils.get(category.text_channels, name=name)
    if ch is None:
        ch = await guild.create_text_channel(name, category=category, overwrites=overwrites, topic=topic,
                                             reason="Raffler setup")
        log.info("setup channel created key=%s", key)
    else:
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
    log.info("setup done guild=%s", guild.id)
