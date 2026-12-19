"""Buyer pop-up forms: search, "I've sent the payment" and the Target order number."""
import logging

import discord

from raffler import config, logging_setup
from raffler.buyer import logic, views
from raffler.shared import cards, perms, ui
from raffler.shared.orders import NotAllowed
from raffler.shared.util import money

log = logging.getLogger("raffler.buyer")


class SearchModal(discord.ui.Modal, title="Search the store"):
    query = discord.ui.TextInput(label="Product name", placeholder="e.g. Elite Trainer Box", max_length=60)

    async def on_submit(self, inter: discord.Interaction):
        logging_setup.interaction_id.set(str(inter.id))
        q = str(self.query.value).strip()
        log.info("modal search user=%s query=%r", inter.user.id, q)
        logic.search_filters[inter.user.id] = q
        await ui.show(inter, views.store_view(inter.user.id, query=q))


class PaidFromModal(discord.ui.Modal):
    def __init__(self, code: str, method: str):
        name = config.PAYMENT_METHODS[method][0]
        super().__init__(title=f"Paid with {name}")
        self.code = code
        self.paid_from = discord.ui.TextInput(label="Name or account you paid from",
                                              placeholder=f"Your {name} name, tag or email", max_length=100)
        self.add_item(self.paid_from)

    async def on_submit(self, inter: discord.Interaction):
        logging_setup.interaction_id.set(str(inter.id))
        log.info("modal paid_from user=%s order=%s paid_from=%r", inter.user.id, self.code, str(self.paid_from.value))
        try:
            logic.owns(inter.user.id, self.code, perms.is_staff(inter.user))
            o = logic.payment_sent(inter.user.id, self.code, str(self.paid_from.value))
        except NotAllowed as e:
            return await ui.deny(inter, str(e))
        await cards.after_change(inter, o)
        await cards.ping_staff(o, f"payment sent – {money(o.due_cents)} via {ui.payment_name(o.pay_method)}. "
                                  f"Please verify.")

    async def on_error(self, inter: discord.Interaction, error: Exception):
        await _modal_error(inter, error, self.code)


class TargetOrderModal(discord.ui.Modal):
    def __init__(self, code: str):
        super().__init__(title=f"{config.RETAILER} order · {code}")
        self.code = code
        self.number = discord.ui.TextInput(label=f"{config.RETAILER} order number", max_length=40)
        self.add_item(self.number)

    async def on_submit(self, inter: discord.Interaction):
        logging_setup.interaction_id.set(str(inter.id))
        log.info("modal target_order user=%s order=%s number=%r", inter.user.id, self.code, str(self.number.value))
        try:
            logic.owns(inter.user.id, self.code, perms.is_staff(inter.user))
            o = logic.placed(inter.user.id, self.code, str(self.number.value))
        except NotAllowed as e:
            return await ui.deny(inter, str(e))
        await cards.after_change(inter, o)

    async def on_error(self, inter: discord.Interaction, error: Exception):
        await _modal_error(inter, error, self.code)


async def _modal_error(inter: discord.Interaction, error: Exception, code: str) -> None:
    log.error("modal failed order=%s", code, exc_info=error)
    try:
        await ui.deny(inter, "Something went wrong. Please try again, or ask staff in your order thread.")
    except discord.HTTPException:
        pass
