"""Each buyer's private order thread in #my-orders (old buyers may still have a shop channel)."""
import asyncio
import contextlib
import logging
import re

import discord

from raffler import config
from raffler.shared import db, perms, runtime
from raffler.shared.db import repo
from raffler.shared.db.models import Order
from raffler.shared.orders import NotAllowed

log = logging.getLogger("raffler.threads")

_locks: dict[int, asyncio.Lock] = {}

Where = discord.Thread | discord.TextChannel


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9-]", "", name.lower().replace(" ", "-"))[:20] or "buyer"


def _guild() -> discord.Guild:
    return runtime.client.get_guild(config.GUILD_ID)


def orders_parent() -> discord.TextChannel | None:
    cid = repo.get_setting("ch:orders")
    return runtime.client.get_channel(int(cid)) if cid else None


async def fetch_where(channel_id: int | None) -> Where | None:
    """A thread or channel by id: from the cache, else from Discord (finds archived threads too)."""
    if not channel_id:
        return None
    guild = _guild()
    ch = guild.get_thread(channel_id) or guild.get_channel(channel_id)
    if ch is None:
        with contextlib.suppress(discord.NotFound, discord.Forbidden):
            ch = await guild.fetch_channel(channel_id)
    return ch


async def _find_existing(member: discord.Member) -> Where | None:
    ch = await fetch_where(repo.get_shop(member.id))
    if ch is not None:
        return ch
    parent = orders_parent()
    if parent is None:
        return None
    # The database row was lost: look for a thread named ...-<user id>.
    suffix = f"-{member.id}"
    for t in parent.threads:
        if t.name.endswith(suffix):
            return t
    with contextlib.suppress(discord.HTTPException):
        async for t in parent.archived_threads(private=True, limit=None):
            if t.name.endswith(suffix):
                return t
    return None


async def create_thread(member: discord.Member) -> discord.Thread:
    parent = orders_parent()
    if parent is None:
        raise NotAllowed("The store isn't fully set up yet – ask staff to run /setup, then try again. Your cart is saved.")
    thread = await parent.create_thread(
        name=f"orders-{slugify(member.display_name)}-{member.id}", type=discord.ChannelType.private_thread,
        invitable=False, auto_archive_duration=10080)
    await thread.add_user(member)
    with db.transaction():
        repo.set_shop(member.id, thread.id)
    log.info("thread created user=%s thread=%s", member.id, thread.id)
    await add_staff(thread)
    return thread


async def add_staff(thread: discord.Thread) -> None:
    """Make the thread show in every staff member's sidebar. Manage Threads already lets staff open it, but
    Discord lists a private thread only for its members. Mentioning the Staff role adds them all. The mention
    is put in by an edit, which doesn't notify anyone, then the message is deleted. Done once per thread."""
    key = f"staff_in:{thread.id}"
    if repo.get_setting(key):
        return
    role = perms.staff_role(thread.guild)
    if role is None:
        return
    try:
        await unarchive(thread)
        msg = await thread.send("Adding staff…", allowed_mentions=discord.AllowedMentions.none())
        await msg.edit(content=f"{role.mention} can see this thread.",
                       allowed_mentions=discord.AllowedMentions(roles=[role]))
        await msg.delete()
    except discord.HTTPException as e:
        log.warning("add staff failed thread=%s status=%s err=%s", thread.id, e.status, e.text)
        return
    with db.transaction():
        repo.set_setting(key, 1)
    log.info("staff added thread=%s", thread.id)


async def add_staff_to_all() -> int:
    """For /setup: add staff to order threads made before add_staff existed."""
    parent = orders_parent()
    if parent is None:
        return 0
    found = list(parent.threads)
    with contextlib.suppress(discord.HTTPException):
        async for t in parent.archived_threads(private=True, limit=None):
            found.append(t)
    done = 0
    for t in found:
        if t.name.startswith("orders-") and not repo.get_setting(f"staff_in:{t.id}"):
            await add_staff(t)
            done += 1
    return done


async def get_or_create_thread(member: discord.Member) -> Where:
    """The buyer's thread (or old shop channel). Only one is ever created, even on a double click."""
    async with _locks.setdefault(member.id, asyncio.Lock()):
        found = await _find_existing(member)  # checks the database again, inside the lock
        if found is not None:
            if repo.get_shop(member.id) != found.id:
                with db.transaction():
                    repo.set_shop(member.id, found.id)
            return found
        return await create_thread(member)


async def unarchive(ch: Where) -> Where:
    """Discord refuses edits to messages in archived threads."""
    if isinstance(ch, discord.Thread) and ch.archived:
        await ch.edit(archived=False)
        log.info("thread unarchived thread=%s", ch.id)
    return ch


async def order_channel(o: Order) -> Where:
    """Where an order's cards live: its thread or old shop channel, creating a thread only if neither exists."""
    ch = await fetch_where(o.channel_id)
    if ch is None:
        guild = _guild()
        member = guild.get_member(o.user_id) or await guild.fetch_member(o.user_id)
        ch = await get_or_create_thread(member)
        with db.transaction():
            repo.update_order(o.code, channel_id=ch.id)
        log.info("order moved order=%s channel=%s", o.code, ch.id)
    return await unarchive(ch)
