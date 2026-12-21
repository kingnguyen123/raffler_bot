"""Target order confirmations found in the mail: fill in the order number by themselves.

Target emails "Thanks for shopping with us! Here's your order #:902003916437093." to the win account
(a Hide My Email address). The watcher in mail_codes.py finds it in the Inbox or in Spam; here we
match the account to the buyer's open order, save the number and move the order to "ordered" –
the same thing as the buyer pressing "I placed my Target order" and typing the number.

Safe against repeats: a number already on the order is skipped, so a restart (which re-reads the
last day of mail) changes nothing. A confirmation sent before the login went out belongs to an
older order on the same account and is ignored.
"""
import logging
from dataclasses import dataclass

from raffler import config
from raffler.shared import cards, db, orders, util
from raffler.shared.db import repo
from raffler.shared.db.models import Order
from raffler.shared.mail_codes import Confirmation

log = logging.getLogger("raffler.confirm")

WAITING = ("login_sent", "ordered")   # orders that can still get a confirmation
CLOCK_SLACK_SECONDS = 300             # email Date vs. our clock


@dataclass(frozen=True)
class Found:
    order: Order
    email: str
    number: str
    accounts_done: int    # accounts of this order that have a number now
    accounts: int         # all accounts of this order


def _numbers(o: Order) -> list[str]:
    return [n.strip() for n in (o.target_order or "").split(",") if n.strip()]


def record(c: Confirmation) -> Found | None:
    """Save one confirmation on its order. None if it matches no waiting order or was saved before."""
    with db.transaction():
        candidates = []
        for o in repo.orders_for_account(c.email, WAITING):
            if c.number in _numbers(o):
                log.debug("confirmation already saved order=%s", o.code)
                return None
            login_at = repo.last_event_at(o.code, "send_login")
            if login_at is None or c.sent_at >= login_at - CLOCK_SLACK_SECONDS:  # None: imported order
                candidates.append(o)
        if not candidates:
            log.info("confirmation matched no waiting order email=%s folder=%s",
                     util.mask_email(c.email), c.folder)
            return None
        wins = {o.code: repo.order_wins(o.code, ("sold", "used")) for o in candidates}
        # Two waiting orders on one account (rare): the one where this account has no number yet, oldest first.
        o = min(candidates, key=lambda o: any(w.target_order for w in wins[o.code]
                                              if (w.email or "").lower() == c.email))
        repo.set_account_number(o.code, c.email, c.number)
        numbers = _numbers(o) + [c.number]
        o = orders.transition(o.code, "placed", None, number=", ".join(numbers), source="email").order
        all_wins = repo.order_wins(o.code, ("sold", "used"))
        accounts = {(w.email or "").lower() for w in all_wins if w.email}
        done = {(w.email or "").lower() for w in all_wins if w.email and w.target_order}
    log.info("confirmation saved order=%s email=%s number=%s folder=%s accounts=%d/%d", o.code,
             util.mask_email(c.email), c.number, c.folder, len(done), len(accounts))
    return Found(o, c.email, c.number, len(done), len(accounts))


async def announce(f: Found) -> None:
    """Update the cards and tell the buyer and staff."""
    acct = f"`{util.mask_email(f.email)}`"
    left = f.accounts - f.accounts_done
    await cards.refresh_cards(f.order)
    await cards.ping_buyer(f.order, f"📦 got your {config.RETAILER} confirmation **#{f.number}** for {acct} – thanks! "
                           + (f"Still waiting on {left} more account{'s' if left != 1 else ''}."
                              if left > 0 else "We'll let you know when it's complete."))
    await cards.ping_staff(f.order, f"📧 {config.RETAILER} confirmation **#{f.number}** found by email for {acct} "
                           f"({f.accounts_done}/{f.accounts} accounts)."
                           + (" Check it and press **Mark complete**." if left <= 0 else ""))


async def handle_new(watcher) -> int:
    """Save and announce every confirmation the watcher found since last time. Returns how many were saved."""
    saved = 0
    for c in watcher.take_confirmations():
        try:
            found = record(c)
        except orders.NotAllowed as e:
            log.info("confirmation skipped email=%s reason=%s", util.mask_email(c.email), e)
            continue
        if found:
            saved += 1
            await announce(found)
    return saved
