"""Staff and admin slash commands: /product, /import, /drop, /credit, /setup, /debug, /sync,
/migrate-shops and /cleanup-shops."""
import logging

import discord
from discord import app_commands

from raffler import config
from raffler.shared import cards, perms, threads, ui, util
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND
from raffler.shared.ui import G, ORANGE, T, btn, card, row, screen, ts, when_text
from raffler.shared.util import money, short, urgency
from raffler.staff import buttons, importer, logic, setup as server_setup, views

log = logging.getLogger("raffler.staff")
GUILD = discord.Object(id=config.GUILD_ID)


async def _staff_only(inter: discord.Interaction) -> bool:
    if perms.is_staff(inter.user):
        return True
    await ui.deny(inter, "Staff only.")
    return False


async def _admin_only(inter: discord.Interaction) -> bool:
    if perms.is_admin(inter.user):
        return True
    await ui.deny(inter, f"Admins only. Discord says your account (ID `{inter.user.id}`) isn't the server "
                         f"owner and has no Administrator role. If that's wrong, add "
                         f"`ADMIN_IDS={inter.user.id}` to the .env file and restart the bot.")
    return False


# ═════════════════════════ /product ═════════════════════════

product_group = app_commands.Group(name="product", description="Staff: manage products")


async def product_autocomplete(inter: discord.Interaction, current: str):
    out = []
    for p in repo.product_autocomplete(current):
        fee = money(p.fee_cents) if p.fee_cents >= 0 else "no fee yet"
        out.append(app_commands.Choice(name=f"#{p.id} {short(p.name)} ({fee})"[:100], value=p.id))
    return out


@product_group.command(name="add", description="Add a raffle product or an in-hand item you ship yourself")
@app_commands.describe(name="Product name", fee="Raffle: the win fee. In-hand: the full price incl. shipping",
                       limit="Per-person limit", image_url="Picture link",
                       quantity="Raffle: wins to add without a CSV. In-hand: how many you have on hand",
                       expires="Raffle with quantity only, e.g. 2026-12-07 10:00 AM",
                       in_hand="True for an item you have on hand and ship to the buyer")
async def product_add(inter: discord.Interaction, name: str, fee: str, limit: int | None = None,
                      image_url: str | None = None, quantity: int | None = None, expires: str | None = None,
                      in_hand: bool = False):
    if await _staff_only(inter):
        msg = logic.product_add(inter.user.id, name, fee, limit, image_url, quantity, expires, in_hand)
        await inter.response.send_message(msg, ephemeral=True)


@product_group.command(name="edit", description="Change a product's fee, limit, name or picture")
@app_commands.autocomplete(product=product_autocomplete)
async def product_edit(inter: discord.Interaction, product: int, fee: str | None = None, limit: int | None = None,
                       name: str | None = None, image_url: str | None = None):
    if await _staff_only(inter):
        msg = logic.product_edit(inter.user.id, product, fee, limit, name, image_url)
        await inter.response.send_message(msg, ephemeral=True)


@product_group.command(name="remove", description="Take a product off the store")
@app_commands.autocomplete(product=product_autocomplete)
async def product_remove(inter: discord.Interaction, product: int):
    if await _staff_only(inter):
        await inter.response.send_message(logic.product_remove(inter.user.id, product), ephemeral=True)


@product_group.command(name="list", description="All products with stock, fee and status")
async def product_list(inter: discord.Interaction):
    if await _staff_only(inter):
        await inter.response.send_message(logic.product_list(), ephemeral=True)


# ═════════════════════════ /import ═════════════════════════

import_group = app_commands.Group(name="import", description="Staff: import CSV files")


@import_group.command(name="wins", description="Import a raffle wins CSV (Email, Product, Completion time)")
@app_commands.describe(file="The CSV file", fee="Win fee for NEW products in this file, e.g. 12",
                       limit="Per-person limit for NEW products")
async def import_wins_cmd(inter: discord.Interaction, file: discord.Attachment, fee: str | None = None,
                          limit: int | None = None):
    if not await _staff_only(inter):
        return
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        fee_cents = util.parse_money(fee) if fee else None
        text = (await file.read()).decode("utf-8-sig", errors="replace")
        s = importer.import_wins(text, fee_cents, limit, filename=file.filename)
    except Exception as e:
        log.exception("import wins failed file=%s", file.filename)
        return await inter.followup.send(f"❌ Import failed: {e}", ephemeral=True)
    lines = [f"📥 **Wins import** · {s['rows']} rows",
             f"✅ **{s['added']}** wins added · ⌛ {s['expired']} already expired · ♻️ {s['duplicates']} already imported"
             + (f" · ⚠️ {s['bad']} unreadable" if s["bad"] else "")]
    needs_fee = False
    for pid, n in s["products"].items():
        p = repo.get_product(pid)
        fee_txt = money(p.fee_cents) if p.fee_cents >= 0 else "**no fee yet**"
        needs_fee |= p.fee_cents < 0
        lines.append(f"• +{n} **{short(p.name)}** (#{pid}) · {fee_txt}")
    if needs_fee:
        lines.append("\n⚠️ Products with no fee stay hidden. Set one with `/product edit product:<name> fee:<amount>`.")
    if s["added"]:
        lines.append("Next: run **/drop** to announce the new wins.")
    await inter.followup.send("\n".join(lines)[:1990], ephemeral=True)


@import_group.command(name="orders", description="Import an orders CSV – marks those accounts as used and updates buyers")
@app_commands.describe(file="The CSV file (email, orderNumber, product, isShipped, isDelivered, isCanceled…)")
async def import_orders_cmd(inter: discord.Interaction, file: discord.Attachment):
    if not await _staff_only(inter):
        return
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        text = (await file.read()).decode("utf-8-sig", errors="replace")
        s, events = importer.import_orders(text, filename=file.filename)
    except Exception as e:
        log.exception("import orders failed file=%s", file.filename)
        return await inter.followup.send(f"❌ Import failed: {e}", ephemeral=True)
    for code, kind, data in events:
        result = logic.apply_import_event(code, kind, data)
        if result is None:
            continue
        o = result.order
        await cards.refresh_cards(o)
        if kind == "cancelled":
            await buttons.announce_target_cancel(o, result.outcome)
        elif kind == "delivered":
            await cards.ping_buyer(o, "🎉 delivered! Enjoy your pull.")
        elif kind == "shipped":
            await cards.ping_buyer(o, "🚚 your order shipped!" + (f" Tracking `{data['tracking']}`" if data["tracking"]
                                                                 else ""))
        elif kind == "ordered":
            await cards.ping_buyer(o, f"📦 we can see your {config.RETAILER} order – we'll update you when it ships.")
    await inter.followup.send(
        f"📥 **Orders import** · {s['rows']} rows\n"
        f"📉 **{s['removed_from_stock']}** accounts taken out of stock · 🧾 {s['bot_orders_updated']} buyer orders "
        f"updated · ♻️ {s['already_known']} already up to date · ❔ {s['unknown']} not found in imported wins",
        ephemeral=True)


# ═════════════════════════ /drop and /credit ═════════════════════════

@app_commands.command(name="drop", description="Staff: announce new wins (one ping per batch)")
async def cmd_drop(inter: discord.Interaction):
    if not await _staff_only(inter):
        return
    ch = cards.channel_for("drops")
    if ch is None:
        return await ui.deny(inter, "Run /setup first.")
    new = logic.drop_candidates()
    if not new:
        return await ui.deny(inter, "Nothing new to announce. Import wins with /import wins (and set a fee).")
    role = perms.alert_role(inter.guild)
    ping = role is not None and logic.drop_may_ping(util.now())
    lines = "\n".join(f"{'📦' if p.kind == IN_HAND else urgency(p.next_exp)} **{short(p.name)}** × {p.stock} · "
                      f"{money(p.fee_cents)} · {when_text(p.kind, p.next_exp)}" for p in new[:15])
    pics = [p.image_url for p in new if p.image_url][:10]
    gallery = discord.ui.MediaGallery(*[discord.MediaGalleryItem(u) for u in pics]) if pics else None
    view = screen(card(
        T((f"{role.mention}\n" if ping else "") + ("# 🎟️ New wins just dropped!" if any(p.kind != IN_HAND for p in new)
                                                   else "# 📦 New items just dropped!")),
        gallery, T(lines),
        T("-# " + " · ".join(x for x in (
            f"Win prices are fees – you pay {config.RETAILER} retail at checkout" if any(p.kind != IN_HAND for p in new)
            else "", "📦 in-hand prices include shipping" if any(p.kind == IN_HAND for p in new) else "") if x)),
        row(btn("Shop now", "browse_store", G, "🛍️")), color=ORANGE))
    await inter.response.defer(ephemeral=True)
    await ch.send(view=view, allowed_mentions=discord.AllowedMentions(roles=[role] if ping else False))
    logic.mark_dropped([p.id for p in new], ping, inter.user.id)
    note = "" if ping else f" (no ping – the last one was under {config.DROP_PING_COOLDOWN_MINUTES} min ago)"
    await inter.followup.send(f"Announced {len(new)} product(s){note}.", ephemeral=True)


@app_commands.command(name="credit", description="Staff: give or take store credit")
@app_commands.describe(amount="Dollars; use a minus sign to take credit away")
async def cmd_credit(inter: discord.Interaction, member: discord.Member, amount: str):
    if await _staff_only(inter):
        balance = logic.give_credit(inter.user.id, member.id, amount)
        await inter.response.send_message(f"{member.mention} now has {money(balance)} store credit.", ephemeral=True)


# ═════════════════════════ admin ═════════════════════════

@app_commands.command(name="setup", description="Admin: build or refresh the server's channels, roles and messages")
@app_commands.default_permissions(administrator=True)
async def cmd_setup(inter: discord.Interaction):
    if not await _admin_only(inter):
        return
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        await server_setup.run_setup(inter.guild)
    except discord.Forbidden:
        log.exception("setup failed")
        return await inter.followup.send("❌ The bot is missing permissions. Give its role **Administrator** "
                                         "(Server Settings → Roles) and run /setup again.", ephemeral=True)
    await inter.followup.send("✅ Server is set up. Give your helpers the **Staff** role.", ephemeral=True)


# ═════════════════════════ /payment ═════════════════════════

payment_group = app_commands.Group(name="payment", description="Staff: who buyers pay")


async def seller_autocomplete(inter: discord.Interaction, current: str):
    return [app_commands.Choice(name=s.name, value=s.id) for s in repo.sellers()
            if current.lower() in s.name.lower()][:25]


@payment_group.command(name="use", description="New orders pay this seller (orders already placed don't change)")
@app_commands.autocomplete(seller=seller_autocomplete)
async def payment_use(inter: discord.Interaction, seller: int):
    if await _staff_only(inter):
        s = logic.use_seller(inter.user.id, seller)
        await inter.response.send_message(f"🔁 New orders now pay **{s.name}**. Orders already placed keep their "
                                          f"seller.", ephemeral=True)


@payment_group.command(name="edit", description="Change a seller's payment handles (type none to remove one)")
@app_commands.autocomplete(seller=seller_autocomplete)
@app_commands.describe(paypal="e.g. @name", venmo="e.g. @name", zelle="email or phone", cashapp="e.g. $name")
async def payment_edit(inter: discord.Interaction, seller: int, paypal: str | None = None, venmo: str | None = None,
                       zelle: str | None = None, cashapp: str | None = None):
    if await _staff_only(inter):
        s = logic.edit_seller(inter.user.id, seller, paypal=paypal, venmo=venmo, zelle=zelle, cashapp=cashapp)
        await inter.response.send_message(f"Saved **{s.name}**. New orders use the new handles.\n\n"
                                          + views.sellers_text(), ephemeral=True)


@payment_group.command(name="list", description="Every seller's handles, and who gets paid now")
async def payment_list(inter: discord.Interaction):
    if await _staff_only(inter):
        await inter.response.send_message(views.sellers_text(), ephemeral=True)


@app_commands.command(name="queue", description="Staff: open orders, oldest wait first")
async def cmd_queue(inter: discord.Interaction):
    if await _staff_only(inter):
        await inter.response.send_message(views.queue_list_text(), ephemeral=True)


debug_group = app_commands.Group(name="debug", description="Staff: look into what happened")


@debug_group.command(name="order", description="An order's full history, oldest first")
async def debug_order(inter: discord.Interaction, code: str):
    if await _staff_only(inter):
        await inter.response.send_message(views.events_text(code.strip().upper()), ephemeral=True)


@app_commands.command(name="sync", description="Admin: update the slash command list in Discord")
@app_commands.default_permissions(administrator=True)
async def cmd_sync(inter: discord.Interaction):
    if not await _admin_only(inter):
        return
    await inter.response.defer(ephemeral=True, thinking=True)
    synced = await inter.client.tree.sync(guild=GUILD)
    log.info("commands synced guild=%s count=%d by=%s", config.GUILD_ID, len(synced), inter.user.id)
    await inter.followup.send(f"✅ Synced {len(synced)} commands.", ephemeral=True)


@app_commands.command(name="migrate-shops", description="Admin: move old shop channels with no open order to threads")
@app_commands.default_permissions(administrator=True)
async def cmd_migrate_shops(inter: discord.Interaction):
    if not await _admin_only(inter):
        return
    await inter.response.defer(ephemeral=True, thinking=True)
    moved, skipped = [], []
    for user_id, channel_id in repo.all_shops().items():
        ch = inter.guild.get_channel(channel_id)
        if not isinstance(ch, discord.TextChannel):
            continue  # already a thread, or the channel is gone
        if repo.open_order_count(user_id) > 0:
            skipped.append(f"{ch.mention} (open order)")
            continue
        member = inter.guild.get_member(user_id)
        if member is None:
            try:
                member = await inter.guild.fetch_member(user_id)
            except discord.NotFound:
                skipped.append(f"{ch.mention} (buyer left the server)")
                continue
        try:
            thread = await threads.create_thread(member)
            await ch.delete(reason="Raffler: moved to a private order thread")
        except discord.HTTPException as e:
            log.warning("migrate shop failed user=%s channel=%s status=%s err=%s", user_id, ch.id, e.status, e.text)
            skipped.append(f"{ch.mention} (error {e.status})")
            continue
        moved.append(f"<@{user_id}> → {thread.mention}")
        log.info("shop migrated user=%s channel=%s thread=%s", user_id, channel_id, thread.id)
    text = (f"**Moved {len(moved)}**\n" + ("\n".join(moved) or "—")
            + f"\n\n**Skipped {len(skipped)}**\n" + ("\n".join(skipped) or "—"))
    await inter.followup.send(text[:1990], ephemeral=True)


@app_commands.command(name="cleanup-shops", description="Admin: list old shop channels the bot no longer uses")
@app_commands.default_permissions(administrator=True)
async def cmd_cleanup_shops(inter: discord.Interaction):
    if not await _admin_only(inter):
        return
    cid = repo.get_setting("cat:orders")
    category = inter.guild.get_channel(int(cid)) if cid else None
    if category is None:
        return await ui.deny(inter, "Run /setup first.")
    known = set(repo.all_shops().values()) | {int(repo.get_setting("ch:orders") or 0)}
    stray = [ch for ch in category.text_channels if ch.id not in known]
    log.info("cleanup shops found=%d by=%s", len(stray), inter.user.id)
    if not stray:
        return await inter.response.send_message("No stray shop channels. 🎉", ephemeral=True)
    lines = [f"{ch.mention} · created {ts(int(ch.created_at.timestamp()), 'd')}" for ch in stray]
    await inter.response.send_message(
        ("These channels aren't saved for any buyer. Check each holds no card for an open order, then delete it "
         "by hand:\n" + "\n".join(lines))[:1990], ephemeral=True)


COMMANDS = [product_group, import_group, debug_group, payment_group, cmd_drop, cmd_credit, cmd_setup, cmd_sync,
            cmd_queue,
            cmd_migrate_shops, cmd_cleanup_shops]


async def setup(bot) -> None:
    for c in COMMANDS:
        bot.tree.add_command(c, guild=GUILD)

