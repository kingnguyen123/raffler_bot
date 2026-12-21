"""Sending the login to the buyer: by staff (the Send login form) or by the bot right after payment.

The login text (the win account emails) is posted in the buyer's thread and never stored or logged.
"""
import logging

import discord

from raffler import config
from raffler.shared import cards, orders, threads
from raffler.shared.db import repo
from raffler.shared.db.models import Order
from raffler.staff import logic, views

log = logging.getLogger("raffler.staff")


async def post_login(o: Order, details: str) -> bool:
    """Post the login card in the buyer's thread. False if Discord refused."""
    try:
        ch = await threads.order_channel(o)
        await ch.send(view=views.login_view(o, details, o.login_deadline),
                      allowed_mentions=discord.AllowedMentions(users=True))
        return True
    except discord.HTTPException as e:
        log.error("send failed call=login_card order=%s status=%s err=%s", o.code, e.status, e.text)
        return False


def will_auto_send(o: Order) -> bool:
    """Is this order one the bot sends the login for by itself, as soon as it's paid?"""
    return config.AUTO_SEND_LOGIN and o.status == "paid" and not orders.is_in_hand(o.code)


async def auto_send(o: Order) -> bool:
    """A raffle order just became paid: send its login now, as the bot. Returns True if it was sent.
    Anything odd (no account email, already sent, Discord error) is left to staff with a ping."""
    o = repo.get_order(o.code)
    if o is None or not will_auto_send(o):
        return False
    wins = repo.order_wins(o.code, ("sold",))
    if not wins or any(not w.email for w in wins):
        log.warning("auto login skipped order=%s reason=no_email wins=%d", o.code, len(wins))
        await cards.ping_staff(o, "⚠️ couldn't send the login automatically – an account has no email. "
                                  "Please **Send login** by hand.")
        return False
    try:
        o = logic.send_login(None, o.code, len(wins)).order
    except orders.NotAllowed as e:  # staff sent it a moment ago
        log.info("auto login skipped order=%s reason=%s", o.code, e)
        return False
    log.info("login sent order=%s accounts=%d by=bot", o.code, len(wins))  # never the text
    await cards.refresh_cards(o)
    if await post_login(o, logic.login_template(o.code)):
        await cards.ping_staff(o, f"🔑 login sent automatically ({len(wins)} account{'s' if len(wins) != 1 else ''}).")
        return True
    await cards.ping_staff(o, "⚠️ the order is marked **login sent**, but posting the login in the buyer's thread "
                              "failed. Send it to them by hand.")
    return False
