"""Staff button handlers on the #order-queue cards. Each starts with a staff check.

HANDLERS maps the custom_id prefix to its handler. Keep every prefix: buttons already
posted in Discord use them.
"""
import logging

from raffler import config
from raffler.shared import cards, orders, perms, ui
from raffler.shared.db import repo
from raffler.shared.db.models import Order
from raffler.shared.orders import NotAllowed, Result
from raffler.shared.util import money
from raffler.staff import login, logic, modals, views

log = logging.getLogger("raffler.staff")


async def _staff_order(inter, code: str) -> Order | None:
    if not perms.is_staff(inter.user):
        await ui.deny(inter, "Staff only.")
        return None
    o = repo.get_order(code)
    if o is None:
        await ui.deny(inter, "Order not found.")
    return o


async def _act(inter, code: str, fn) -> Result | None:
    """Run one staff action. If the card was out of date, say why and redraw it."""
    o = await _staff_order(inter, code)
    if o is None:
        return None
    try:
        result = fn(inter.user.id, o.code)
    except NotAllowed as e:
        await ui.deny(inter, str(e))
        await cards.refresh_cards(o)
        return None
    await cards.after_change(inter, result.order)
    return result


async def h_sverify(inter, args):
    r = await _act(inter, args[0], logic.verify)
    if r:
        if orders.is_in_hand(r.order.code):
            await cards.ping_buyer(r.order, "✅ payment verified – we're packing your items.")
        elif login.will_auto_send(r.order):
            await cards.ping_buyer(r.order, "✅ payment verified – here's your login.")
        else:
            await cards.ping_buyer(r.order, "✅ payment verified – your login is coming next.")
        if r.outcome and r.outcome.startswith("split:"):  # mixed order: the in-hand part got its own order
            await cards.post_split_orders(r.order)
        await login.auto_send(r.order)


async def h_sreject(inter, args):
    r = await _act(inter, args[0], logic.reject)
    if r:
        await cards.ping_buyer(r.order, f"⚠️ we couldn't find your payment. Check you sent exactly "
                                        f"{money(r.order.due_cents)} to the right account, then tap **I've sent the "
                                        f"payment** again. Questions? Type here.")


async def h_scancel(inter, args):
    r = await _act(inter, args[0], logic.cancel)
    if r:
        await cards.ping_buyer(r.order, "this order was cancelled by staff. Type here if you have questions.")


async def h_slogin(inter, args):
    o = await _staff_order(inter, args[0])
    if o is None:
        return
    if o.status != "paid":
        await ui.deny(inter, "This order isn't waiting for a login.")
        return await cards.refresh_cards(o)
    await inter.response.send_modal(modals.LoginModal(o.code))


async def announce_target_cancel(o: Order, outcome: str | None) -> None:
    if outcome == "choose":
        await cards.ping_buyer(o, f"⚠️ {config.RETAILER} cancelled this order. Pick a **new account** or a **refund** "
                                  f"on your order card.")
    else:
        await cards.ping_buyer(o, f"⚠️ {config.RETAILER} cancelled this order again and the replacements are used "
                                  f"up, so you'll get a refund of {money(o.due_cents)}.")
        await cards.ping_staff(o, f"replacements used up – please refund {money(o.due_cents)}.")


async def h_stcancel(inter, args):
    r = await _act(inter, args[0], logic.target_cancel)
    if r:
        await announce_target_cancel(r.order, r.outcome)


async def h_sbuyerfail(inter, args):
    r = await _act(inter, args[0], logic.buyer_fault)
    if r:
        credit = r.order.due_cents + r.order.credit_used
        await cards.ping_buyer(r.order, f"this order didn't go through because of the card, address or quantity used "
                                        f"at checkout. Per the store policy you got **{money(credit)} store credit**.")


async def h_srefunded(inter, args):
    r = await _act(inter, args[0], logic.refunded)
    if r:
        await cards.ping_buyer(r.order, f"↩️ refund of {money(r.order.due_cents)} sent.")


async def h_sdone(inter, args):
    """Mark complete. Raffle orders first ask for the retailer order number (filled in if the buyer gave it)."""
    o = await _staff_order(inter, args[0])
    if o is None:
        return
    if orders.is_in_hand(o.code):  # shipped already, with tracking: nothing more to ask
        r = await _act(inter, o.code, logic.complete)
        if r:
            await cards.ping_buyer(r.order, "🎉 all done – enjoy!")
        return
    if o.status not in ("login_sent", "ordered", "shipped"):
        await ui.deny(inter, "This order can't be completed yet.")
        return await cards.refresh_cards(o)
    await inter.response.send_modal(modals.CompleteModal(o.code, o.target_order))


async def h_sship(inter, args):
    """Mark shipped (in-hand orders): ask for the tracking number."""
    o = await _staff_order(inter, args[0])
    if o is None:
        return
    if o.status != "paid" or not orders.is_in_hand(o.code):
        await ui.deny(inter, "This order isn't waiting to be shipped.")
        return await cards.refresh_cards(o)
    await inter.response.send_modal(modals.ShipModal(o.code))


async def h_snext(inter, args):
    """The queue summary's Next button: the order that has waited longest for staff, shown privately."""
    if not perms.is_staff(inter.user):
        return await ui.deny(inter, "Staff only.")
    waiting = repo.queue_orders(orders.STAFF_ACTION_STATUSES)
    if not waiting:
        return await ui.deny(inter, "Nothing is waiting on staff. 🎉")
    o, since = waiting[0]
    log.info("queue next order=%s by=%s", o.code, inter.user.id)
    await inter.response.send_message(view=views.staff_view(o), ephemeral=True)


async def h_spayswitch(inter, args):
    """Switch payments to another seller from the queue summary."""
    if not perms.is_staff(inter.user):
        return await ui.deny(inter, "Staff only.")
    seller = logic.use_seller(inter.user.id, int(args[0]) if args and args[0].isdigit() else 0)
    await ui.show(inter, views.queue_summary_view())  # redraw the summary right away
    await inter.followup.send(f"🔁 New orders now pay **{seller.name}**. Orders already placed keep their seller.",
                              ephemeral=True)


# custom_id prefix → handler. Keep these names: buttons already posted on Discord use them.
HANDLERS = {
    "sverify": h_sverify,
    "sreject": h_sreject,
    "scancel": h_scancel,
    "slogin": h_slogin,
    "stcancel": h_stcancel,
    "sbuyerfail": h_sbuyerfail,
    "srefunded": h_srefunded,
    "sdone": h_sdone,
    "sship": h_sship,
    "snext": h_snext,
    "spayswitch": h_spayswitch,
}
