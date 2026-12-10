"""Everything staff click or type: the #order-queue card buttons, sending logins, Target
cancellations, /product, /import, /drop, /credit and /setup. Buttons are listed in HANDLERS
at the bottom; bot.py routes clicks here."""
import discord
from discord import app_commands

import config
from database import db
import importer
import texts
from common import (
    after_change, alert_role, btn, card, channel_for, deny, G, get_order, GREEN, GUILD, is_admin, is_staff,
    live_products, log, mention_for, money, now, ORANGE, order_channel, order_wins, P, parse_money,
    parse_time, ping_buyer, ping_staff, post_or_edit, refresh_cards, refresh_stock, release_order, row,
    screen, sep, set_status, set_wins, short, T, TEAL, tree, ts, urgency,
)


# ═════════════════════════ staff screens ═════════════════════════

def login_view(o, details, deadline):
    return screen(card(
        T(f"<@{o['user_id']}>\n## 🔑 Your login · `{o['code']}`"),
        T(f"```\n{details}\n```"),
        T(f"Check out on {config.RETAILER} by **{ts(deadline)}** ({ts(deadline, 'R')}).\n"
          f"• Use **your own** shipping address and card – apartment/unit on Address Line 1.\n"
          f"• When it goes through, remove your card and address from the account.\n"
          f"• Then tap **I placed my {config.RETAILER} order** on your order card."),
        color=GREEN))


def info_view(key, button=None):
    title, body = texts.info_page(key, mention_for)
    return screen(card(T(f"# {title}"), sep(), T(body), sep(line=False), T(f"-# {config.FOOTER}"),
                       row(button) if button else None, color=ORANGE if key != "storefront" else TEAL))


class LoginModal(discord.ui.Modal):
    def __init__(self, code):
        super().__init__(title=f"Send login · {code}")
        self.code = code
        default = "\n\n".join(f"Account {i}: {w['email'] or ''}\nPassword: "
                              for i, w in enumerate(order_wins(code, ("sold",)), 1)) or "Email: \nPassword: "
        self.details = discord.ui.TextInput(label="Login details (add the passwords)", style=discord.TextStyle.paragraph,
                                            default=default[:1500], max_length=1500)
        self.add_item(self.details)

    async def on_submit(self, inter):
        o = get_order(self.code)
        if not o or o["status"] != "paid":
            return await deny(inter, "This order isn't waiting for a login.")
        expiry = db.q1("SELECT MIN(expires_at) AS t FROM wins WHERE order_code=? AND status='sold'", (self.code,))["t"]
        deadline = now() + config.LOGIN_WINDOW_MINUTES * 60
        if expiry:
            deadline = min(deadline, expiry)
        set_status(self.code, "login_sent", login_deadline=deadline)
        o = get_order(self.code)
        ch = await order_channel(o)
        await ch.send(view=login_view(o, str(self.details.value).strip(), deadline),
                      allowed_mentions=discord.AllowedMentions(users=True))
        await after_change(inter, o)


async def staff_order(inter, code):
    if not is_staff(inter.user):
        await deny(inter, "Staff only.")
        return None
    o = get_order(code)
    if not o:
        await deny(inter, "Order not found.")
    return o


# ═════════════════════════ button handlers: staff ═════════════════════════

async def h_sverify(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    if o["status"] != "payment_sent":
        return await after_change(inter, o)
    set_status(o["code"], "paid")
    set_wins(o["code"], ("reserved",), "sold")
    await after_change(inter, o)
    await ping_buyer(o, "✅ payment verified – your login is coming next.")


async def h_sreject(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    if o["status"] != "payment_sent":
        return await after_change(inter, o)
    set_status(o["code"], "awaiting_payment")
    await after_change(inter, o)
    await ping_buyer(o, f"⚠️ we couldn't find your payment. Check you sent exactly {money(o['due_cents'])} to the "
                        f"right account, then tap **I've sent the payment** again. Questions? Type here.")


async def h_scancel(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    if o["status"] not in ("awaiting_payment", "payment_sent"):
        return await after_change(inter, o)
    release_order(o, "cancelled")
    await after_change(inter, o)
    await ping_buyer(o, "this order was cancelled by staff. Type here if you have questions.")
    await refresh_stock()


async def h_slogin(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    if o["status"] != "paid":
        return await after_change(inter, o)
    await inter.response.send_modal(LoginModal(o["code"]))


def target_cancel_db(o):
    """Target cancelled: the accounts are spent. Returns 'choose' or 'refund'."""
    set_wins(o["code"], ("sold", "used"), "cancelled")
    if o["replacements"] < config.MAX_REPLACEMENTS:
        set_status(o["code"], "target_cancelled")
        return "choose"
    set_status(o["code"], "refund_requested")
    return "refund"


async def announce_target_cancel(o, outcome):
    if outcome == "choose":
        await ping_buyer(o, f"⚠️ {config.RETAILER} cancelled this order. Pick a **new account** or a **refund** "
                            f"on your order card.")
    else:
        await ping_buyer(o, f"⚠️ {config.RETAILER} cancelled this order again and the replacements are used up, "
                            f"so you'll get a refund of {money(o['due_cents'])}.")
        await ping_staff(o, f"replacements used up – please refund {money(o['due_cents'])}.")


async def h_stcancel(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    if o["status"] not in ("login_sent", "ordered", "shipped"):
        return await after_change(inter, o)
    outcome = target_cancel_db(o)
    await after_change(inter, o)
    await announce_target_cancel(o, outcome)


async def h_sbuyerfail(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    if o["status"] not in ("login_sent", "ordered", "shipped"):
        return await after_change(inter, o)
    credit = o["due_cents"] + o["credit_used"]
    db.add_credit(o["user_id"], credit)
    set_wins(o["code"], ("sold", "used"), "cancelled")
    set_status(o["code"], "credited")
    await after_change(inter, o)
    await ping_buyer(o, f"this order didn't go through because of the card, address or quantity used at checkout. "
                        f"Per the store policy you got **{money(credit)} store credit**.")


async def h_srefunded(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    if o["status"] != "refund_requested":
        return await after_change(inter, o)
    set_status(o["code"], "refunded")
    if o["credit_used"]:
        db.add_credit(o["user_id"], o["credit_used"])
    await after_change(inter, o)
    await ping_buyer(o, f"↩️ refund of {money(o['due_cents'])} sent.")


async def h_sdone(inter, args):
    o = await staff_order(inter, args[0])
    if not o:
        return
    set_wins(o["code"], ("sold",), "used")
    set_status(o["code"], "complete")
    await after_change(inter, o)
    await ping_buyer(o, "🎉 all done – enjoy your pull!")


# ═════════════════════════ slash commands: staff ═════════════════════════

product_group = app_commands.Group(name="product", description="Staff: manage products")
import_group = app_commands.Group(name="import", description="Staff: import CSV files")


async def product_autocomplete(inter, current: str):
    rows_ = db.q("SELECT id, name, fee_cents FROM products WHERE active=1 ORDER BY id DESC LIMIT 100")
    out = []
    for r in rows_:
        if current.lower() in r["name"].lower():
            fee = money(r["fee_cents"]) if r["fee_cents"] >= 0 else "no fee yet"
            out.append(app_commands.Choice(name=f"#{r['id']} {short(r['name'])} ({fee})"[:100], value=r["id"]))
    return out[:25]


@product_group.command(name="add", description="Add a product (stock comes from /import wins, or quantity + expires)")
@app_commands.describe(name="Product name", fee="Win fee, e.g. 5 or 12.50", limit="Per-person limit",
                       image_url="Picture link", quantity="Optional: add this many wins without a CSV",
                       expires="Needed with quantity, e.g. 2026-12-07 10:00 AM")
async def product_add(inter: discord.Interaction, name: str, fee: str, limit: int | None = None,
                      image_url: str | None = None, quantity: int | None = None, expires: str | None = None):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    try:
        fee_cents = parse_money(fee)
        exp = parse_time(expires) if quantity else None
    except ValueError as e:
        return await deny(inter, f"Couldn't read that: {e}")
    if quantity and exp <= now():
        return await deny(inter, "That expiry time is in the past.")
    p = importer.find_product(name)
    t = now()
    if p is None:
        cur = db.ex("INSERT INTO products(name, fee_cents, qty, per_person_limit, expires_at, image_url, created_at) "
                    "VALUES(?,?,0,?,0,?,?)", (name.strip(), fee_cents, limit or config.DEFAULT_LIMIT, image_url, t))
        pid = cur.lastrowid
    else:
        pid = p["id"]
        db.ex("UPDATE products SET fee_cents=? WHERE id=?", (fee_cents, pid))
    for _ in range(max(0, quantity or 0)):
        db.conn.execute("INSERT INTO wins(product_id, email, expires_at, status, source, created_at) "
                        "VALUES(?, NULL, ?, 'available', 'manual', ?)", (pid, exp, t))
    db.ex("UPDATE products SET announced=0 WHERE id=?", (pid,))
    await inter.response.send_message(
        f"Saved **{short(name)}** at {money(fee_cents)}" + (f" with {quantity} wins expiring {ts(exp)}" if quantity else "")
        + ". Run **/drop** to announce it.", ephemeral=True)
    await refresh_stock()


@product_group.command(name="edit", description="Change a product's fee, limit, name or picture")
@app_commands.autocomplete(product=product_autocomplete)
async def product_edit(inter: discord.Interaction, product: int, fee: str | None = None, limit: int | None = None,
                       name: str | None = None, image_url: str | None = None):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    if not db.q1("SELECT 1 FROM products WHERE id=?", (product,)):
        return await deny(inter, "Product not found.")
    changes = {}
    try:
        if fee:
            changes["fee_cents"] = parse_money(fee)
        if limit is not None:
            changes["per_person_limit"] = max(1, limit)
        if name:
            changes["name"] = name.strip()
        if image_url is not None:
            changes["image_url"] = image_url or None
    except ValueError as e:
        return await deny(inter, f"Couldn't read that: {e}")
    if not changes:
        return await deny(inter, "Nothing to change.")
    db.ex(f"UPDATE products SET {', '.join(k + '=?' for k in changes)} WHERE id=?", (*changes.values(), product))
    await inter.response.send_message(f"Updated product #{product}.", ephemeral=True)
    await refresh_stock()


@product_group.command(name="remove", description="Take a product off the store")
@app_commands.autocomplete(product=product_autocomplete)
async def product_remove(inter: discord.Interaction, product: int):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    db.ex("UPDATE products SET active=0 WHERE id=?", (product,))
    db.ex("DELETE FROM carts WHERE product_id=?", (product,))
    await inter.response.send_message(f"Removed product #{product} from the store.", ephemeral=True)
    await refresh_stock()


@product_group.command(name="list", description="All products with stock, fee and status")
async def product_list(inter: discord.Interaction):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    t = now()
    rows_ = db.q("""SELECT p.*,
        (SELECT COUNT(*) FROM wins w WHERE w.product_id=p.id AND w.status='available' AND w.expires_at>?) AS avail,
        (SELECT COUNT(*) FROM wins w WHERE w.product_id=p.id AND w.status IN ('reserved','sold')) AS pending,
        (SELECT MIN(expires_at) FROM wins w WHERE w.product_id=p.id AND w.status='available' AND w.expires_at>?) AS nx
        FROM products p WHERE p.active=1 ORDER BY p.id DESC LIMIT 25""", (t, t))
    lines = []
    for p in rows_:
        fee = money(p["fee_cents"]) if p["fee_cents"] >= 0 else "⚠️ **no fee – hidden**"
        lines.append(f"`#{p['id']}` **{short(p['name'])}** · {fee} · {p['avail']} available · {p['pending']} in orders"
                     f" · limit {p['per_person_limit']}" + (f" · next expiry {ts(p['nx'], 'R')}" if p["nx"] else ""))
    await inter.response.send_message(("\n".join(lines) or "No products.")[:1990], ephemeral=True)


@import_group.command(name="wins", description="Import a raffle wins CSV (Email, Product, Completion time)")
@app_commands.describe(file="The CSV file", fee="Win fee for NEW products in this file, e.g. 12",
                       limit="Per-person limit for NEW products")
async def import_wins_cmd(inter: discord.Interaction, file: discord.Attachment, fee: str | None = None,
                          limit: int | None = None):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        fee_cents = parse_money(fee) if fee else None
        text = (await file.read()).decode("utf-8-sig", errors="replace")
        s = importer.import_wins(text, parse_time, fee_cents, limit)
    except Exception as e:
        log.exception("Wins import failed")
        return await inter.followup.send(f"❌ Import failed: {e}", ephemeral=True)
    lines = [f"📥 **Wins import** · {s['rows']} rows",
             f"✅ **{s['added']}** wins added · ⌛ {s['expired']} already expired · ♻️ {s['duplicates']} already imported"
             + (f" · ⚠️ {s['bad']} unreadable" if s["bad"] else "")]
    needs_fee = []
    for pid, n in s["products"].items():
        p = db.q1("SELECT * FROM products WHERE id=?", (pid,))
        fee_txt = money(p["fee_cents"]) if p["fee_cents"] >= 0 else "**no fee yet**"
        if p["fee_cents"] < 0:
            needs_fee.append(p)
        lines.append(f"• +{n} **{short(p['name'])}** (#{pid}) · {fee_txt}")
    if needs_fee:
        lines.append("\n⚠️ Products with no fee stay hidden. Set one with `/product edit product:<name> fee:<amount>`.")
    if s["added"]:
        lines.append("Next: run **/drop** to announce the new wins.")
    await inter.followup.send("\n".join(lines)[:1990], ephemeral=True)
    await refresh_stock()


@import_group.command(name="orders", description="Import an orders CSV – marks those accounts as used and updates buyers")
@app_commands.describe(file="The CSV file (email, orderNumber, product, isShipped, isDelivered, isCanceled…)")
async def import_orders_cmd(inter: discord.Interaction, file: discord.Attachment):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        text = (await file.read()).decode("utf-8-sig", errors="replace")
        s, events = importer.import_orders(text)
    except Exception as e:
        log.exception("Orders import failed")
        return await inter.followup.send(f"❌ Import failed: {e}", ephemeral=True)
    for code, kind, data in events:
        o = get_order(code)
        try:
            if kind == "cancelled":
                outcome = target_cancel_db(o)
                await refresh_cards(o)
                await announce_target_cancel(o, outcome)
            elif kind == "delivered":
                set_wins(code, ("sold",), "used")
                set_status(code, "complete", target_order=data["number"] or o["target_order"],
                           tracking=data["tracking"] or o["tracking"])
                await refresh_cards(o)
                await ping_buyer(o, "🎉 delivered! Enjoy your pull.")
            elif kind == "shipped":
                set_wins(code, ("sold",), "used")
                set_status(code, "shipped", target_order=data["number"] or o["target_order"],
                           tracking=data["tracking"] or o["tracking"])
                await refresh_cards(o)
                await ping_buyer(o, "🚚 your order shipped!" + (f" Tracking `{data['tracking']}`" if data["tracking"] else ""))
            elif kind == "ordered":
                set_wins(code, ("sold",), "used")
                set_status(code, "ordered", target_order=data["number"] or o["target_order"])
                await refresh_cards(o)
                await ping_buyer(o, f"📦 we can see your {config.RETAILER} order – we'll update you when it ships.")
        except discord.HTTPException as e:
            log.warning("Couldn't update %s: %s", code, e)
    await inter.followup.send(
        f"📥 **Orders import** · {s['rows']} rows\n"
        f"📉 **{s['removed_from_stock']}** accounts taken out of stock · 🧾 {s['bot_orders_updated']} buyer orders "
        f"updated · ♻️ {s['already_known']} already up to date · ❔ {s['unknown']} not found in imported wins",
        ephemeral=True)
    await refresh_stock()


tree.add_command(product_group, guild=GUILD)
tree.add_command(import_group, guild=GUILD)


@tree.command(name="drop", description="Staff: announce new wins (one ping per batch)", guild=GUILD)
async def cmd_drop(inter: discord.Interaction):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    ch = channel_for("drops")
    if ch is None:
        return await deny(inter, "Run /setup first.")
    new = [p for p in live_products() if not p["announced"]]
    if not new:
        return await deny(inter, "Nothing new to announce. Import wins with /import wins (and set a fee).")
    role = alert_role(inter.guild)
    last = int(db.get_setting("last_drop_ping", "0"))
    ping = role is not None and now() - last >= config.DROP_PING_COOLDOWN_MINUTES * 60
    lines = "\n".join(f"{urgency(p['next_exp'])} **{short(p['name'])}** × {p['stock']} · {money(p['fee_cents'])} "
                      f"· expires {ts(p['next_exp'], 'R')}" for p in new[:15])
    pics = [p["image_url"] for p in new if p["image_url"]][:10]
    gallery = discord.ui.MediaGallery(*[discord.MediaGalleryItem(u) for u in pics]) if pics else None
    view = screen(card(
        T((f"{role.mention}\n" if ping else "") + "# 🎟️ New wins just dropped!"),
        gallery, T(lines),
        T(f"-# Prices are win fees – you pay {config.RETAILER} retail at checkout."),
        row(btn("Shop now", "browse_store", G, "🛍️")), color=ORANGE))
    await ch.send(view=view, allowed_mentions=discord.AllowedMentions(roles=[role] if ping else False))
    if ping:
        db.set_setting("last_drop_ping", now())
    for p in new:
        db.ex("UPDATE products SET announced=1 WHERE id=?", (p["id"],))
    await refresh_stock()
    note = "" if ping else f" (no ping – the last one was under {config.DROP_PING_COOLDOWN_MINUTES} min ago)"
    await inter.response.send_message(f"Announced {len(new)} product(s){note}.", ephemeral=True)


@tree.command(name="credit", description="Staff: give or take store credit", guild=GUILD)
@app_commands.describe(amount="Dollars; use a minus sign to take credit away")
async def cmd_credit(inter: discord.Interaction, member: discord.Member, amount: str):
    if not is_staff(inter.user):
        return await deny(inter, "Staff only.")
    try:
        neg = amount.strip().startswith("-")
        cents = parse_money(amount.strip().lstrip("-")) * (-1 if neg else 1)
    except ValueError:
        return await deny(inter, "Enter an amount like 5 or -5.")
    db.add_credit(member.id, cents)
    await inter.response.send_message(f"{member.mention} now has {money(db.get_credit(member.id))} store credit.",
                                      ephemeral=True)


@tree.command(name="setup", description="Admin: build or refresh the server's channels, roles and messages",
              guild=GUILD)
@app_commands.default_permissions(administrator=True)
async def cmd_setup(inter: discord.Interaction):
    if not is_admin(inter.user):
        return await deny(inter, f"Admins only. Discord says your account (ID `{inter.user.id}`) isn't the server "
                                 f"owner and has no Administrator role. If that's wrong, add "
                                 f"`ADMIN_IDS={inter.user.id}` to the .env file and restart the bot.")
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        await run_setup(inter.guild)
    except discord.Forbidden:
        log.exception("Setup failed")
        return await inter.followup.send("❌ The bot is missing permissions. Give its role **Administrator** "
                                         "(Server Settings → Roles) and run /setup again.", ephemeral=True)
    await inter.followup.send("✅ Server is set up. Give your helpers the **Staff** role.", ephemeral=True)


# ═════════════════════════ setup ═════════════════════════

async def get_or_create_role(guild, name, **kwargs):
    role = discord.utils.get(guild.roles, name=name)
    if role is None:
        role = await guild.create_role(name=name, reason="Raffler setup", **kwargs)
    return role


async def get_or_create_category(guild, key, name, overwrites):
    cid = db.get_setting(f"cat:{key}")
    cat = guild.get_channel(int(cid)) if cid else None
    if cat is None:
        cat = discord.utils.get(guild.categories, name=name)
    if cat is None:
        cat = await guild.create_category(name, overwrites=overwrites, reason="Raffler setup")
    else:
        await cat.edit(overwrites=overwrites)
    db.set_setting(f"cat:{key}", cat.id)
    return cat


async def get_or_create_channel(guild, key, name, category, overwrites, topic):
    cid = db.get_setting(f"ch:{key}")
    ch = guild.get_channel(int(cid)) if cid else None
    if ch is None:
        ch = discord.utils.get(category.text_channels, name=name)
    if ch is None:
        ch = await guild.create_text_channel(name, category=category, overwrites=overwrites, topic=topic,
                                             reason="Raffler setup")
    else:
        await ch.edit(overwrites=overwrites, topic=topic, category=category)
    db.set_setting(f"ch:{key}", ch.id)
    return ch


async def run_setup(guild: discord.Guild):
    staff = await get_or_create_role(guild, config.STAFF_ROLE, colour=discord.Colour(ORANGE), hoist=True)
    await get_or_create_role(guild, config.ALERT_ROLE, mentionable=True)
    everyone, me = guild.default_role, guild.me
    bot_ow = discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True,
                                         read_message_history=True, manage_channels=True, mention_everyone=True)
    info_ow = {everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False,
                                                     create_public_threads=False, create_private_threads=False,
                                                     add_reactions=True, read_message_history=True),
               staff: discord.PermissionOverwrite(send_messages=True), me: bot_ow}
    open_ow = {everyone: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                     read_message_history=True), me: bot_ow}
    hidden_ow = {everyone: discord.PermissionOverwrite(view_channel=False),
                 staff: discord.PermissionOverwrite(view_channel=True, send_messages=True), me: bot_ow}

    for i, (cat_name, channels, kind) in enumerate(texts.LAYOUT):
        cat_key = {"info": f"info{i}", "open": "community", "orders": "orders", "staff": "staff"}[kind]
        ow = {"info": info_ow, "open": open_ow, "orders": hidden_ow, "staff": hidden_ow}[kind]
        cat = await get_or_create_category(guild, cat_key, cat_name, ow)
        for ch_name, key, topic in channels:
            if kind == "staff":
                ch_ow = hidden_ow
            elif kind == "info" or key in texts.READ_ONLY_IN_OPEN:
                ch_ow = info_ow
            else:
                ch_ow = open_ow
            await get_or_create_channel(guild, key, ch_name, cat, ch_ow, topic)

    alerts_btn = btn("Drop alerts on / off", "alerts", P, "🔔")
    for key in ("start_here", "buying_guide", "quick_answers", "store_policy", "buyer_tips"):
        await post_or_edit(key, channel_for(key), info_view(key, alerts_btn if key == "start_here" else None))
    await post_or_edit("storefront", channel_for("storefront"),
                       info_view("storefront", btn("Browse store", "browse_store", G, "🛍️")))
    await post_or_edit("drops_intro", channel_for("drops"), info_view("drops", alerts_btn))
    await refresh_stock()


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
}
