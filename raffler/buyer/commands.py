"""Buyer slash commands. Same names, options and descriptions as the old bot; all answers are private."""
import discord
from discord import app_commands

from raffler import config
from raffler.buyer import buttons, logic, views
from raffler.shared import perms, ui
from raffler.shared.db import repo
from raffler.shared.util import money


@app_commands.command(name="shop", description="Open the store")
async def cmd_shop(inter: discord.Interaction):
    await buttons.h_browse_store(inter, [])


@app_commands.command(name="search", description="Find wins by name")
async def cmd_search(inter: discord.Interaction, query: str):
    logic.search_filters[inter.user.id] = query.strip()
    await ui.show(inter, views.store_view(inter.user.id, query=query.strip()))


@app_commands.command(name="cart", description="Your cart")
async def cmd_cart(inter: discord.Interaction):
    await ui.show(inter, views.cart_view(inter.user.id))


@app_commands.command(name="checkout", description="Check out your cart")
async def cmd_checkout(inter: discord.Interaction):
    await buttons.h_checkout(inter, [])


@app_commands.command(name="orders", description="Your orders")
async def cmd_orders(inter: discord.Interaction):
    await ui.show(inter, views.orders_view(inter.user.id))


@app_commands.command(name="order", description="One order by its code, e.g. SH-AB12CD34")
async def cmd_order(inter: discord.Interaction, code: str):
    o = logic.owns(inter.user.id, code.strip(), perms.is_staff(inter.user))
    await inter.response.send_message(view=views.order_view(o), ephemeral=True)


@app_commands.command(name="credits", description="Your store credit")
async def cmd_credits(inter: discord.Interaction):
    await inter.response.send_message(f"💳 Your store credit: **{money(repo.get_credit(inter.user.id))}**",
                                      ephemeral=True)


COMMANDS = [cmd_shop, cmd_search, cmd_cart, cmd_checkout, cmd_orders, cmd_order, cmd_credits]


async def setup(bot) -> None:
    for c in COMMANDS:
        bot.tree.add_command(c, guild=discord.Object(id=config.GUILD_ID))
