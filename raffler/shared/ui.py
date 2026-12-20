"""Layout building blocks for Discord's card layout (Components V2), and how screens are shown."""
import logging

import discord

from raffler import config
from raffler.shared import util
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND, OrderItem

log = logging.getLogger("raffler.ui")

# Brand colours: deep teal + ticket orange
TEAL = 0x0E9488
ORANGE = 0xF97316
GREEN = 0x22C55E
AMBER = 0xF59E0B
RED = 0xEF4444
SLATE = 0x64748B
PAGE_SIZE = 4
CART_ROWS = 4

# status: (label, emoji, colour). Used by the buyer's order card and the staff queue card.
STATUS = {
    "awaiting_payment": ("Waiting for your payment", "🟡", AMBER),
    "payment_sent": ("Payment sent – staff are verifying", "🔎", AMBER),
    "paid": ("Payment verified – login coming", "✅", TEAL),
    "login_sent": (f"Login sent – check out on {config.RETAILER}", "🔑", TEAL),
    "ordered": (f"Ordered on {config.RETAILER}", "📦", TEAL),
    "shipped": ("Shipped – on its way", "🚚", TEAL),
    "complete": ("Complete", "🎉", GREEN),
    "target_cancelled": (f"{config.RETAILER} cancelled – pick new account or refund", "⚠️", RED),
    "refund_requested": ("Refund requested", "↩️", SLATE),
    "refunded": ("Refunded", "↩️", SLATE),
    "credited": ("Store credit issued", "💳", SLATE),
    "expired": ("Cancelled – not paid in time", "⌛", RED),
    "cancelled": ("Cancelled", "✖️", RED),
}

P, S, G, D = (discord.ButtonStyle.primary, discord.ButtonStyle.secondary, discord.ButtonStyle.success,
              discord.ButtonStyle.danger)


class Screen(discord.ui.LayoutView):
    """A card layout that discord.py doesn't track – clicks go through the router in bot.py."""

    def is_finished(self) -> bool:
        return True


def screen(*items) -> Screen:
    v = Screen(timeout=None)
    for it in items:
        if it is not None:
            v.add_item(it)
    return v


def T(text: str) -> discord.ui.TextDisplay:
    return discord.ui.TextDisplay(text)


def sep(big: bool = False, line: bool = True) -> discord.ui.Separator:
    return discord.ui.Separator(visible=line, spacing=discord.SeparatorSpacing.large if big
                                else discord.SeparatorSpacing.small)


def card(*children, color: int = TEAL) -> discord.ui.Container:
    return discord.ui.Container(*[c for c in children if c is not None], accent_colour=color)


def row(*buttons) -> discord.ui.ActionRow:
    return discord.ui.ActionRow(*[b for b in buttons if b is not None])


def btn(label, cid, style=discord.ButtonStyle.secondary, emoji=None, disabled=False) -> discord.ui.Button:
    return discord.ui.Button(label=label or None, custom_id=cid, style=style, emoji=emoji, disabled=disabled)


def link(label, url, emoji=None) -> discord.ui.Button:
    return discord.ui.Button(label=label, url=url, style=discord.ButtonStyle.link, emoji=emoji)


def nav(uid: int, current: str | None, cart_count: int) -> discord.ui.ActionRow:
    return row(
        btn("Home", "nav:home", P if current == "home" else S, "🏠"),
        btn("Shop", "nav:shop", P if current == "shop" else S, "🛍️"),
        btn(f"Cart ({cart_count})" if cart_count else "Cart", "nav:cart", P if current == "cart" else S, "🛒"),
        btn("Orders", "nav:orders", P if current == "orders" else S, "📦"),
        btn("Help", "nav:help", P if current == "help" else S, "❔"),
    )


# ═════════════════════════ text helpers ═════════════════════════

def ts(t, style: str = "f") -> str:
    """A Discord timestamp: everyone sees it in their own time zone."""
    return f"<t:{int(t)}:{style}>"


def jump(channel_id, message_id=None) -> str:
    url = f"https://discord.com/channels/{config.GUILD_ID}/{channel_id}"
    return f"{url}/{message_id}" if message_id else url


def mention_for(key: str) -> str:
    """#channel mention for a channel key from /setup (ch:<key> in settings)."""
    cid = repo.get_setting(f"ch:{key}")
    return f"<#{cid}>" if cid else f"#{key}"


def items_text(items: list[OrderItem]) -> str:
    return "\n".join(f"**{i.qty}×** {'📦 ' if i.kind == IN_HAND else ''}{util.short(i.product_name)} · "
                     f"{util.money(i.fee_cents)} each" for i in items)


def when_text(kind: str, next_exp: int | None) -> str:
    """How long a product lasts: a win's expiry, or 📦 in hand (in-hand items don't expire)."""
    if kind == IN_HAND:
        return "📦 in hand · ships to you"
    return f"{util.urgency(next_exp)} win expires {ts(next_exp, 'R')}" if next_exp else ""


def payment_name(key: str | None) -> str:
    from raffler.shared import sellers  # sellers -> repo; imported here to keep ui's imports light
    return sellers.method_name(key)


# ═════════════════════════ answering ═════════════════════════

async def show(inter: discord.Interaction, view) -> None:
    """A button or modal click swaps the screen it came from; a slash command answers privately."""
    if inter.message is not None and inter.type in (discord.InteractionType.component,
                                                    discord.InteractionType.modal_submit):
        try:
            if inter.response.is_done():
                await inter.edit_original_response(view=view)
            else:
                await inter.response.edit_message(view=view)
            return
        except discord.HTTPException as e:  # e.g. an old-style message that can't become a card
            log.info("edit failed call=show status=%s err=%s, sending a new one", e.status, e.text)
            if inter.response.is_done():
                await inter.followup.send(view=view, ephemeral=True)
                return
    if inter.response.is_done():
        await inter.followup.send(view=view, ephemeral=True)
    else:
        await inter.response.send_message(view=view, ephemeral=True)


async def deny(inter: discord.Interaction, text: str) -> None:
    """A short private answer, e.g. 'Staff only.'"""
    if inter.response.is_done():
        await inter.followup.send(text, ephemeral=True)
    else:
        await inter.response.send_message(text, ephemeral=True)
