"""Raffler – a Discord store bot for selling raffle wins.

Run from the repo root:  python backend/bot.py   (needs a .env file – see README.md)

This file only starts the bot: it routes button clicks to buyer.py / staff.py, syncs the slash
commands and runs the background loop. Shared code lives in common.py.

Every screen is built with Discord's card layout (Components V2). Buttons are routed by their
custom_id in on_interaction, so they keep working after the bot restarts.
"""
import logging

import discord
from discord.ext import tasks

import config
from database import db
import buyer
import common
import staff
from common import (
    client, deny, GUILD, log, now, ping_buyer, refresh_cards, refresh_stock, release_order, stock_signature,
    tree,
)


# ═════════════════════════ button router ═════════════════════════

# Each side lists its own buttons; a name used twice would silently break one of them.
HANDLERS = {**buyer.HANDLERS, **staff.HANDLERS}
assert len(HANDLERS) == len(buyer.HANDLERS) + len(staff.HANDLERS), "same button name used twice"


@client.event
async def on_interaction(inter: discord.Interaction):
    if inter.type != discord.InteractionType.component:
        return
    cid = inter.data.get("custom_id", "")
    parts = cid.split(":")
    handler = HANDLERS.get(parts[0])
    try:
        if not handler:  # a button from an older version of the bot
            return await deny(inter, "This screen is out of date – press **🏠 Home** on a newer screen or type `/shop`.")
        await handler(inter, parts[1:])
    except Exception:
        log.exception("Error handling %s", cid)
        try:
            await deny(inter, "Something went wrong. Please try again, or type here for staff.")
        except discord.HTTPException:
            pass


# ═════════════════════════ background work ═════════════════════════

@tasks.loop(seconds=60)
async def housekeeping():
    try:
        expired = db.q("SELECT * FROM orders WHERE status='awaiting_payment' AND hold_until<?", (now(),))
        for o in expired:
            release_order(o, "expired")
            try:
                await refresh_cards(o)
                await ping_buyer(o, "⌛ the hold ended before payment, so this order was cancelled and the wins "
                                    "went back on sale.")
            except discord.HTTPException as e:
                log.warning("Couldn't notify about %s: %s", o["code"], e)
        if expired or stock_signature() != common._last_stock_sig:
            await refresh_stock()
    except Exception:
        log.exception("Housekeeping failed")


@client.event
async def on_ready():
    await tree.sync(guild=GUILD)
    if not housekeeping.is_running():
        housekeeping.start()
    log.info("Logged in as %s – commands synced to guild %s", client.user, config.GUILD_ID)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.TOKEN or not config.GUILD_ID:
        raise SystemExit("Set DISCORD_TOKEN and GUILD_ID in the .env file first (see README.md).")
    db.init(config.DB_PATH)
    client.run(config.TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
