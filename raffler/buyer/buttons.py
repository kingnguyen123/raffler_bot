"""Buyer button handlers. Each one: check who's asking, call one logic function, redraw.

HANDLERS maps the custom_id prefix to its handler. Keep every prefix: buttons already
posted in Discord use them. NotAllowed raised here is shown to the user by the router.
"""
import asyncio
import logging

import discord

from raffler import config
from raffler.buyer import logic, modals, views
from raffler.shared import cards, db, mail_codes, orders, perms, sellers, threads, ui, util
from raffler.shared.db import repo
from raffler.shared.ui import ts
from raffler.shared.util import mask_email, money
from raffler.shared.orders import NotAllowed
from raffler.staff import login as staff_login

log = logging.getLogger("raffler.buyer")


def _query(uid: int) -> str | None:
    return logic.search_filters.get(uid)


# ═════════════════════════ shopping ═════════════════════════

async def h_nav(inter, args):
    uid, what = inter.user.id, args[0] if args else "home"
    if what == "home":
        await ui.show(inter, views.home_view(inter.user))
    elif what in ("shop", "browse"):  # browse: old alias
        await ui.show(inter, views.store_view(uid, query=_query(uid)))
    elif what == "search":
        await inter.response.send_modal(modals.SearchModal())
    elif what == "cart":
        await ui.show(inter, views.cart_view(uid))
    elif what == "orders":
        await ui.show(inter, views.orders_view(uid))
    elif what == "help":
        await ui.show(inter, views.help_view(uid))


async def h_browse(inter, args):
    await ui.show(inter, views.store_view(inter.user.id, int(args[0]), query=_query(inter.user.id)))


async def h_clearf(inter, args):
    logic.search_filters.pop(inter.user.id, None)
    await ui.show(inter, views.store_view(inter.user.id))


async def h_add(inter, args):
    uid, pid, page = inter.user.id, int(args[0]), int(args[1]) if len(args) > 1 else 0
    _, msg = logic.add_to_cart(uid, pid)
    await ui.show(inter, views.store_view(uid, page, msg, query=_query(uid)))


async def h_cinc(inter, args):
    problem = logic.change_qty(inter.user.id, int(args[0]), +1)
    await ui.show(inter, views.cart_view(inter.user.id, problem))


async def h_cdec(inter, args):
    logic.change_qty(inter.user.id, int(args[0]), -1)
    await ui.show(inter, views.cart_view(inter.user.id))


async def h_crem(inter, args):
    msg = logic.remove_line(inter.user.id, int(args[0]))
    await ui.show(inter, views.cart_view(inter.user.id, msg))


async def h_cartempty(inter, args):
    msg = logic.empty_cart(inter.user.id)
    await ui.show(inter, views.cart_view(inter.user.id, msg))


_checkout_locks: dict[int, asyncio.Lock] = {}


async def h_checkout(inter, args):
    member = inter.user
    if not isinstance(member, discord.Member):
        return await ui.deny(inter, "Check out inside the server.")
    lock = _checkout_locks.setdefault(member.id, asyncio.Lock())
    if lock.locked():  # a double click: the first one is already placing the order
        log.info("checkout double click ignored user=%s", member.id)
        return await inter.response.defer()
    if logic.needs_address(member.id):  # in-hand items ship: ask where to first
        return await inter.response.send_modal(modals.AddressModal(repo.last_address(member.id), place_order))
    await place_order(inter, None)


async def place_order(inter, ship_address: str | None):
    """Check out the cart. Called by the Check out button, /checkout, or the shipping address form."""
    member = inter.user
    lock = _checkout_locks.setdefault(member.id, asyncio.Lock())
    if lock.locked():
        log.info("checkout double click ignored user=%s", member.id)
        return await inter.response.defer()
    async with lock:
        # Creating a thread can take longer than the 3 seconds Discord allows, so answer first.
        if inter.message is not None and inter.type in (discord.InteractionType.component,
                                                        discord.InteractionType.modal_submit):
            await inter.response.defer()
        else:
            await inter.response.defer(ephemeral=True, thinking=True)
        if not repo.cart_lines(member.id):
            return await ui.show(inter, views.cart_view(member.id, "⚠️ Your cart is empty."))
        thread = await threads.get_or_create_thread(member)
        order, problem = logic.checkout(member.id, thread.id, ship_address)
        if problem:
            return await ui.show(inter, views.cart_view(member.id, f"⚠️ {problem}"))
        msg = await thread.send(view=views.order_view(order))
        with db.transaction():
            repo.update_order(order.code, order_msg_id=msg.id)
        await ui.show(inter, views.order_placed_view(member.id, order, msg.jump_url))
    await cards.refresh_queue_card(order)
    await cards.post_split_orders(order)  # paid in full with credit: the in-hand part gets its own card
    if order.status == "paid":  # fully covered by store credit
        if staff_login.will_auto_send(order):
            await cards.ping_staff(order, "paid with store credit – sending the login now.")
            await staff_login.auto_send(order)
        else:
            todo = "ship it" if orders.is_in_hand(order.code) else "send the login"
            await cards.ping_staff(order, f"paid with store credit – please {todo}.")
        for child in repo.child_orders(order.code):
            await cards.ping_staff(child, "paid with store credit – please ship it.")


# ═════════════════════════ the order card ═════════════════════════

async def _act(inter, code: str, fn, *args):
    """Run one order action. If the card was out of date, say why and redraw it."""
    o = logic.owns(inter.user.id, code, perms.is_staff(inter.user))
    try:
        o = fn(inter.user.id, o.code, *args)
    except NotAllowed as e:
        await ui.deny(inter, str(e))
        await cards.refresh_cards(o)
        return None
    await cards.after_change(inter, o)
    return o


async def h_paym(inter, args):
    method = args[1] if len(args) > 1 else ""
    await _act(inter, args[0], logic.choose_pay_method, method)


async def h_chg(inter, args):
    await _act(inter, args[0], logic.clear_pay_method)


async def h_sent(inter, args):
    o = logic.owns(inter.user.id, args[0], perms.is_staff(inter.user))
    if o.status != "awaiting_payment" or not o.pay_method or o.pay_method not in sellers.methods_for_order(o):
        return await cards.after_change(inter, o)
    await inter.response.send_modal(modals.PaidFromModal(o.code, o.pay_method))


async def h_ordcancel(inter, args):
    await _act(inter, args[0], logic.cancel)


async def h_placed(inter, args):
    o = logic.owns(inter.user.id, args[0], perms.is_staff(inter.user))
    if o.status not in ("login_sent", "ordered"):
        await ui.deny(inter, "This order can't be updated right now.")
        return await cards.refresh_cards(o)
    await inter.response.send_modal(modals.TargetOrderModal(o.code))


async def h_repl(inter, args):
    o = await _act(inter, args[0], logic.new_account)
    if o:
        if staff_login.will_auto_send(o):
            await cards.ping_staff(o, "buyer picked a **new account** – new accounts are assigned, sending the login now.")
            await staff_login.auto_send(o)
        else:
            await cards.ping_staff(o, "buyer picked a **new account** – new accounts are assigned, please send the login.")


async def h_refund(inter, args):
    o = await _act(inter, args[0], logic.ask_refund)
    if o:
        await cards.ping_staff(o, f"buyer wants a **refund** of {money(o.due_cents)}.")


async def h_order(inter, args):  # "View order" links from older messages
    o = logic.owns(inter.user.id, args[0], perms.is_staff(inter.user))
    await inter.response.send_message(view=views.order_view(o), ephemeral=True)


async def h_ordref(inter, args):
    o = logic.owns(inter.user.id, args[0], perms.is_staff(inter.user))
    await cards.after_change(inter, o)


# ═════════════════════════ public buttons ═════════════════════════

async def h_browse_store(inter, args):
    """Storefront, drop and stock card button: the private home screen."""
    if not isinstance(inter.user, discord.Member):
        return await ui.deny(inter, "Use this inside the server.")
    await inter.response.send_message(view=views.home_view(inter.user), ephemeral=True)


async def h_alerts(inter, args):
    role = perms.alert_role(inter.guild)
    if not role:
        return await ui.deny(inter, "The Drop Alerts role doesn't exist yet. Ask staff to run /setup.")
    if role in inter.user.roles:
        await inter.user.remove_roles(role, reason="Drop alerts off")
        await inter.response.send_message("🔕 Drop alerts are **off**.", ephemeral=True)
    else:
        await inter.user.add_roles(role, reason="Drop alerts on")
        await inter.response.send_message("🔔 Drop alerts are **on** – you'll be pinged once per drop.",
                                          ephemeral=True)
    log.info("alerts user=%s on=%s", inter.user.id, role not in inter.user.roles)


# ═════════════════════════ sign-in codes ═════════════════════════

CODE_POLL_SECONDS = 5                    # how often a waiting message checks again
_code_waiters: dict[str, asyncio.Task] = {}  # order code -> the background wait for its code


def _code_text(found) -> str:
    return (f"🔑 Newest code for `{mask_email(found.email)}`:\n# {found.code}\n"
            f"Sent at **{ts(found.sent_at, 't')}** ({ts(found.sent_at, 'R')}). "
            f"Asked {config.RETAILER} for a new code after that? Wait a few seconds and press again "
            f"– older codes stop working.\n-# Only you can see this")


def _resend_text(emails: list[str]) -> str:
    return (f"⌛ No code after {config.CODE_WAIT_MINUTES} minutes for "
            f"{', '.join(f'`{mask_email(e)}`' for e in emails)}.\n"
            f"On the {config.RETAILER} sign-in page, click **Resend code**, then press **Get sign-in code** again.")


RESEND_STALE_MINUTES = 15   # a login older than this (e.g. the bot was off) gets no late reminder


async def remind_resend(watcher, now: int) -> int:
    """CODE_WAIT_MINUTES after the login went out, if no sign-in code has reached the inbox for the
    order's accounts, ping the buyer ONCE to click Resend code on the Target sign-in page.
    Call it right after a successful mail check. Returns how many buyers were reminded."""
    wait = config.CODE_WAIT_MINUTES * 60
    reminded = 0
    for o, since in repo.queue_orders(("login_sent",)):
        if now - since < wait:
            break  # oldest first: the rest were sent later
        key = f"resend:{o.code}:{since}"  # since: a login sent again (new account) gets its own reminder
        if repo.get_setting(key):
            continue
        with db.transaction():
            repo.set_setting(key, now)  # saved first, so a restart never pings twice
        if now - since > (config.CODE_WAIT_MINUTES + RESEND_STALE_MINUTES) * 60:
            continue
        if o.login_deadline and now >= o.login_deadline:
            continue
        emails = [w.email for w in repo.order_wins(o.code, ("sold", "used")) if w.email]
        found = watcher.get(emails, now) if emails else None
        if not emails or (found is not None and found.sent_at >= since - 60):
            continue  # a code came in after the login: nothing to remind
        log.info("resend reminder order=%s emails=%s waited_s=%d", o.code,
                 ",".join(mask_email(e) for e in emails), now - since)
        accounts = ", ".join(f"`{mask_email(e)}`" for e in emails)
        await cards.ping_buyer(o, f"⌛ no {config.RETAILER} sign-in code has come in yet for {accounts}. "
                                  f"On the {config.RETAILER} sign-in page, click **Resend code** – then press "
                                  f"**Get sign-in code** on your order card.")
        reminded += 1
    return reminded


async def h_code(inter, args):
    """Get sign-in code: the newest Target code for this order's account(s), shown only to the presser.
    If there's none yet, keep watching for a few minutes and change the message when it arrives."""
    watcher = mail_codes.watcher
    if watcher is None:
        return await ui.deny(inter, "Sign-in codes aren't set up. Ask staff in your order thread.")
    o, emails = logic.code_request(inter.user.id, args[0] if args else "", perms.is_staff(inter.user), util.now())
    await inter.response.defer(ephemeral=True, thinking=True)  # Gmail can take a few seconds
    try:
        await asyncio.wait_for(watcher.check_now(), timeout=20)  # shared with anyone else pressing right now
    except Exception as e:
        log.warning("code check failed order=%s user=%s err=%r", o.code, inter.user.id, e)
        return await inter.followup.send("Couldn't reach the code inbox right now. Try again in a minute, or ask "
                                         "staff in your order thread.", ephemeral=True)
    now = util.now()
    found = watcher.get(emails, now)
    age = now - found.sent_at if found else None
    log.info("code request order=%s user=%s emails=%s found=%s age_s=%s", o.code, inter.user.id,
             ",".join(mask_email(e) for e in emails), found is not None, age)  # never the code
    logic.record_code_fetch(inter.user.id, o.code, found.email if found else None, age)
    if found is not None:
        return await inter.followup.send(_code_text(found), ephemeral=True)
    msg = await inter.followup.send(
        f"⏳ No code yet for {', '.join(f'`{mask_email(e)}`' for e in emails)}.\n"
        f"Ask {config.RETAILER} to send a sign-in code. I'll keep checking for {config.CODE_WAIT_MINUTES} minutes "
        f"and show it **here** as soon as it arrives.", ephemeral=True, wait=True)
    old = _code_waiters.pop(o.code, None)
    if old is not None:  # a newer press takes over
        old.cancel()
    _code_waiters[o.code] = asyncio.create_task(_wait_for_code(inter.user.id, o.code, emails, msg, now))


async def _wait_for_code(uid: int, order_code: str, emails: list[str], msg, started: int) -> None:
    """Check again every few seconds; change the buyer's message to the code, or to "tap Resend code"."""
    watcher = mail_codes.watcher
    try:
        while util.now() - started < config.CODE_WAIT_MINUTES * 60:
            await asyncio.sleep(CODE_POLL_SECONDS)
            try:
                await asyncio.wait_for(watcher.check_now(), timeout=20)
            except Exception as e:
                log.debug("code wait check failed order=%s err=%r", order_code, e)
                continue
            now = util.now()
            found = watcher.get(emails, now)
            if found is not None:
                log.info("code wait found order=%s user=%s email=%s waited_s=%d", order_code, uid,
                         mask_email(found.email), now - started)
                logic.record_code_fetch(uid, order_code, found.email, now - found.sent_at)
                await msg.edit(content=_code_text(found))
                return
        log.info("code wait timeout order=%s user=%s minutes=%d", order_code, uid, config.CODE_WAIT_MINUTES)
        await msg.edit(content=_resend_text(emails))
    except discord.HTTPException as e:
        log.warning("edit failed call=code_wait order=%s status=%s err=%s", order_code, e.status, e.text)
    except Exception:
        log.exception("code wait failed order=%s", order_code)
    finally:
        if _code_waiters.get(order_code) is asyncio.current_task():
            _code_waiters.pop(order_code, None)


# custom_id prefix → handler. Keep these names: buttons already posted on Discord use them.
HANDLERS = {
    "nav": h_nav,
    "browse": h_browse,
    "clearf": h_clearf,
    "add": h_add,
    "cinc": h_cinc,
    "cdec": h_cdec,
    "crem": h_crem,
    "cartempty": h_cartempty,
    "checkout": h_checkout,
    "paym": h_paym,
    "pay": h_paym,          # old alias
    "chg": h_chg,
    "sent": h_sent,
    "ordcancel": h_ordcancel,
    "placed": h_placed,
    "repl": h_repl,
    "refund": h_refund,
    "order": h_order,
    "ordref": h_ordref,
    "browse_store": h_browse_store,
    "alerts": h_alerts,
    "code": h_code,
}

