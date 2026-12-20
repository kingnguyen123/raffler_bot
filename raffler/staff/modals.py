"""Staff forms. Send login: the login text is posted in the buyer's thread and never stored or logged.
Mark complete: asks for the retailer order number. Mark shipped: asks for the tracking number."""
import logging

import discord

from raffler import config, logging_setup
from raffler.shared import cards, threads, ui
from raffler.shared.orders import NotAllowed
from raffler.staff import logic, views

log = logging.getLogger("raffler.staff")


class LoginModal(discord.ui.Modal):
    def __init__(self, code: str):
        super().__init__(title=f"Send login · {code}")
        self.code = code
        self.details = discord.ui.TextInput(label="Login details (add the passwords)",
                                            style=discord.TextStyle.paragraph,
                                            default=logic.login_template(code), max_length=1500)
        self.add_item(self.details)

    async def on_submit(self, inter: discord.Interaction):
        logging_setup.interaction_id.set(str(inter.id))
        details = str(self.details.value).strip()
        accounts = max(1, details.lower().count("password"))
        try:
            o = logic.send_login(inter.user.id, self.code, accounts).order
        except NotAllowed as e:
            return await ui.deny(inter, str(e))
        log.info("login sent order=%s accounts=%d by=%s", o.code, accounts, inter.user.id)  # never the text
        await cards.after_change(inter, o)
        try:
            ch = await threads.order_channel(o)
            await ch.send(view=views.login_view(o, details, o.login_deadline),
                          allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException as e:
            log.error("send failed call=login_card order=%s status=%s err=%s", o.code, e.status, e.text)
            await inter.followup.send(f"⚠️ The order is marked **login sent**, but posting the login in the buyer's "
                                      f"thread failed ({e.status}). Send it to them by hand.", ephemeral=True)

    async def on_error(self, inter: discord.Interaction, error: Exception):
        log.error("modal failed order=%s", self.code, exc_info=error)
        try:
            await ui.deny(inter, "Something went wrong. Please try again.")
        except discord.HTTPException:
            pass


class CompleteModal(discord.ui.Modal):
    def __init__(self, code: str, number: str | None = None):
        super().__init__(title=f"Mark complete · {code}")
        self.code = code
        self.number = discord.ui.TextInput(label=f"{config.RETAILER} order number", default=number or None,
                                           placeholder="The confirmation number from the order", max_length=40)
        self.add_item(self.number)

    async def on_submit(self, inter: discord.Interaction):
        logging_setup.interaction_id.set(str(inter.id))
        try:
            o = logic.complete(inter.user.id, self.code, str(self.number.value)).order
        except NotAllowed as e:
            return await ui.deny(inter, str(e))
        log.info("order complete order=%s number=%r by=%s", o.code, o.target_order, inter.user.id)
        await cards.after_change(inter, o)
        await cards.ping_buyer(o, f"🎉 all done – {config.RETAILER} order **{o.target_order}**. Enjoy your pull!")

    async def on_error(self, inter: discord.Interaction, error: Exception):
        log.error("modal failed order=%s", self.code, exc_info=error)
        try:
            await ui.deny(inter, "Something went wrong. Please try again.")
        except discord.HTTPException:
            pass


class ShipModal(discord.ui.Modal):
    def __init__(self, code: str):
        super().__init__(title=f"Mark shipped · {code}")
        self.code = code
        self.tracking = discord.ui.TextInput(label="Tracking number", placeholder="e.g. USPS 9400 1000 0000 0000",
                                             max_length=80)
        self.add_item(self.tracking)

    async def on_submit(self, inter: discord.Interaction):
        logging_setup.interaction_id.set(str(inter.id))
        try:
            o = logic.ship(inter.user.id, self.code, str(self.tracking.value)).order
        except NotAllowed as e:
            return await ui.deny(inter, str(e))
        log.info("order shipped order=%s by=%s", o.code, inter.user.id)
        await cards.after_change(inter, o)
        await cards.ping_buyer(o, f"🚚 your items shipped – tracking `{o.tracking}`.")

    async def on_error(self, inter: discord.Interaction, error: Exception):
        log.error("modal failed order=%s", self.code, exc_info=error)
        try:
            await ui.deny(inter, "Something went wrong. Please try again.")
        except discord.HTTPException:
            pass
