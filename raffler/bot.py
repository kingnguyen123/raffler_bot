"""The Discord bot: start-up, the button router, slash command logging and the background loops.

Run with:  python -m raffler          (add --sync the first time, or after adding/renaming a command)
"""
import asyncio
import contextlib
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from raffler import config, logging_setup
from raffler.buyer import buttons as buyer_buttons, views as buyer_views
from raffler.shared import cards, confirmations, db, mail_codes, orders, runtime, stock, ui, util
from raffler.shared.db import migrate, repo
from raffler.staff import buttons as staff_buttons, views as staff_views

log = logging.getLogger("raffler.bot")
GUILD = discord.Object(id=config.GUILD_ID)
OUT_OF_DATE = "This screen is out of date – press **🏠 Home** on a newer screen or type `/shop`."
SOMETHING_WRONG = "Something went wrong. Please try again, or ask staff in your order thread."


def _options(inter: discord.Interaction) -> str:
    """A slash command's options for the log, with anything password-like masked."""
    parts = []
    for name, value in inter.namespace:
        if "pass" in name.lower():
            value = "***"
        elif isinstance(value, discord.Attachment):
            value = f"{value.filename}({value.size}b)"
        elif isinstance(value, (discord.Member, discord.User, discord.Role, discord.abc.GuildChannel)):
            value = value.id
        parts.append(f"{name}={value!r}")
    return " ".join(parts)


class RafflerTree(app_commands.CommandTree):
    async def interaction_check(self, inter: discord.Interaction) -> bool:
        logging_setup.interaction_id.set(str(inter.id))
        if inter.type == discord.InteractionType.application_command:
            log.info("command user=%s name=%s %s", inter.user.id, inter.command.qualified_name if inter.command
                     else "?", _options(inter))
        return True

    async def on_error(self, inter: discord.Interaction, error: app_commands.AppCommandError) -> None:
        original = getattr(error, "original", error)
        if isinstance(original, orders.NotAllowed):
            with contextlib.suppress(discord.HTTPException):
                await ui.deny(inter, str(original))
            return
        name = inter.command.qualified_name if inter.command else "?"
        log.error("command failed name=%s user=%s", name, inter.user.id, exc_info=original)
        with contextlib.suppress(discord.HTTPException):
            await ui.deny(inter, SOMETHING_WRONG)


class RafflerBot(commands.Bot):
    def __init__(self, sync: bool):
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default(),
                         tree_cls=RafflerTree)
        self.sync_on_start = sync
        self.handlers: dict = {}

    async def setup_hook(self) -> None:
        runtime.client = self
        db.connect(config.DB_PATH)
        migrate.run(db.conn)
        repo.load_settings()
        cards.render_order_card = buyer_views.order_view
        cards.render_queue_card = staff_views.staff_view
        cards.render_stock_card = buyer_views.stock_view
        cards.render_queue_summary = staff_views.queue_summary_view
        cards.render_buyer_post = staff_views.buyer_post_view
        await self.load_extension("raffler.buyer.commands")
        await self.load_extension("raffler.staff.commands")
        self.handlers = {**buyer_buttons.HANDLERS, **staff_buttons.HANDLERS}
        assert len(self.handlers) == len(buyer_buttons.HANDLERS) + len(staff_buttons.HANDLERS), \
            "same custom_id prefix in buyer and staff"
        self.add_listener(self.route, "on_interaction")
        if self.sync_on_start:
            synced = await self.tree.sync(guild=GUILD)
            log.info("commands synced guild=%s count=%d", config.GUILD_ID, len(synced))
        stock.mark_dirty()  # draw the stock card and the queue summary once after start-up
        stock.mark_dirty("queue_summary")
        housekeeping.start()
        redraw_loop.start()
        mail_codes.watcher = mail_codes.make(config.MAILBOXES)
        if mail_codes.watcher is not None:
            mail_loop.start()
            log.info("mail on inboxes=%s", ", ".join(f"{seller or 'shared'}:{util.mask_email(user)}"
                                                      for seller, _, user, _ in config.MAILBOXES))
        else:
            log.info("mail off (no SELLER_n_MAIL_USER / SELLER_n_MAIL_APP_PASSWORD set)")

    async def on_ready(self) -> None:  # runs again after every reconnect: never sync here
        log.info("ready user=%s guild=%s", self.user, config.GUILD_ID)

    async def route(self, inter: discord.Interaction) -> None:
        """Every button click: split the custom_id on ':' and call the handler for its prefix."""
        if inter.type != discord.InteractionType.component:
            return  # slash commands are handled by the tree, modals by discord.py
        logging_setup.interaction_id.set(str(inter.id))
        cid = inter.data.get("custom_id", "")
        log.info("click user=%s cid=%s channel=%s", inter.user.id, cid, inter.channel_id)
        prefix, *args = cid.split(":")
        handler = self.handlers.get(prefix)
        try:
            if handler is None:
                return await ui.deny(inter, OUT_OF_DATE)
            await handler(inter, args)
        except orders.NotAllowed as e:
            with contextlib.suppress(discord.HTTPException):
                await ui.deny(inter, str(e))
        except discord.HTTPException as e:
            log.error("discord call failed cid=%s status=%s err=%s", cid, e.status, e.text, exc_info=True)
            with contextlib.suppress(discord.HTTPException):
                await ui.deny(inter, SOMETHING_WRONG)
        except Exception:
            log.exception("handler failed cid=%s", cid)
            with contextlib.suppress(discord.HTTPException):
                await ui.deny(inter, SOMETHING_WRONG)


# ═════════════════════════ background loops ═════════════════════════

_last_check = {"t": 0}


@tasks.loop(seconds=60)
async def housekeeping():
    """Expire unpaid holds, and notice wins that expired so the stock card drops them."""
    started = time.monotonic()
    try:
        now = util.now()
        expired = repo.expired_holds(now)
        for o in expired:
            try:
                o = orders.transition(o.code, "expire", actor_id=None).order
            except orders.NotAllowed:
                continue  # paid in the meantime
            stock.mark_dirty()
            await cards.refresh_cards(o)
            await cards.ping_buyer(o, "⌛ the hold ended before payment, so this order was cancelled and the wins "
                                      "went back on sale.")
        await remind_staff(now)
        if _last_check["t"] and repo.wins_expired_between(_last_check["t"], now):
            stock.mark_dirty()
        _last_check["t"] = now
        ms = (time.monotonic() - started) * 1000
        (log.info if expired else log.debug)("housekeeping expired=%d ms=%d", len(expired), ms)
    except Exception:
        log.exception("housekeeping failed")


async def remind_staff(now: int) -> None:
    """One ping per order and step when it has waited too long for Verify payment or Send login / Ship."""
    wait = config.QUEUE_REMIND_MINUTES * 60
    for o, since in repo.queue_orders(("payment_sent", "paid")):
        if now - since < wait:
            break  # oldest first: the rest waited less
        key = f"remind:{o.code}:{o.status}"
        if repo.get_setting(key):
            continue
        with db.transaction():
            repo.set_setting(key, now)  # saved first, so a restart never pings twice
        todo = {"payment_sent": "please verify the payment"}.get(
            o.status, "please ship it" if orders.is_in_hand(o.code) else "please send the login")
        log.info("queue reminder order=%s status=%s waited_min=%d", o.code, o.status, (now - since) // 60)
        await cards.ping_staff(o, f"⏰ waiting {(now - since) // 60} min – {todo}.")


@tasks.loop(seconds=10)
async def redraw_loop():
    try:
        if await cards.redraw_stock_if_dirty():
            log.info("stock card redrawn")
    except Exception:
        log.exception("stock redraw failed")
    try:
        if await cards.redraw_queue_summary_if_dirty():
            log.debug("queue summary redrawn")
    except Exception:
        log.exception("queue summary redraw failed")


_mail_failures = {"n": 0}


@tasks.loop(seconds=5)
async def mail_loop():
    """Check the mail (Inbox + Spam) every few seconds, but only while some order waits on a sign-in code
    or a Target order confirmation."""
    if mail_codes.watcher is None or not repo.count_status(*confirmations.WAITING):
        return
    try:
        await asyncio.wait_for(mail_codes.watcher.check_now(), timeout=30)
        await confirmations.handle_new(mail_codes.watcher)
        await buyer_buttons.remind_resend(mail_codes.watcher, util.now())
        if _mail_failures["n"]:
            log.info("mail check ok again after failures=%d", _mail_failures["n"])
        _mail_failures["n"] = 0
    except Exception as e:
        _mail_failures["n"] += 1
        if _mail_failures["n"] in (1, 10) or _mail_failures["n"] % 120 == 0:  # don't fill the log every 5 s
            log.warning("mail check failed failures=%d err=%r", _mail_failures["n"], e)


@housekeeping.before_loop
@redraw_loop.before_loop
@mail_loop.before_loop
async def _wait_until_ready():
    await runtime.client.wait_until_ready()


def run(sync: bool = False) -> None:
    log.info("starting guild=%s db=%s sync=%s", config.GUILD_ID, config.DB_PATH, sync)
    RafflerBot(sync).run(config.TOKEN, log_handler=None)
