"""Shared by the buyer and staff sides: the Discord client, constants, helpers, layout blocks,
stock and order logic, and the order / staff / stock cards that both sides keep up to date."""
import logging
import random
import re
import string
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import discord
from discord import app_commands

import config
from database import db

log = logging.getLogger("raffler")
TZ = ZoneInfo(config.TIMEZONE)
GUILD = discord.Object(id=config.GUILD_ID)

# Brand colours: deep teal + ticket orange
TEAL = 0x0E9488
ORANGE = 0xF97316
GREEN = 0x22C55E
AMBER = 0xF59E0B
RED = 0xEF4444
SLATE = 0x64748B
PAGE_SIZE = 4
CART_ROWS = 4

ACTIVE_STATUSES = ("awaiting_payment", "payment_sent", "paid", "login_sent", "ordered", "shipped",
                   "target_cancelled", "refund_requested", "complete", "credited")
STATUS = {  # label, emoji, colour
    "awaiting_payment": ("Waiting for your payment", "🟡", AMBER),
    "payment_sent": ("Payment sent – staff are verifying", "🔎", AMBER),
    "paid": ("Payment verified – login coming", "✅", TEAL),
    "login_sent": ("Login sent – check out on Target", "🔑", TEAL),
    "ordered": ("Ordered on Target", "📦", TEAL),
    "shipped": ("Shipped – on its way", "🚚", TEAL),
    "complete": ("Complete", "🎉", GREEN),
    "target_cancelled": ("Target cancelled – pick new account or refund", "⚠️", RED),
    "refund_requested": ("Refund requested", "↩️", SLATE),
    "refunded": ("Refunded", "↩️", SLATE),
    "credited": ("Store credit issued", "💳", SLATE),
    "expired": ("Cancelled – not paid in time", "⌛", RED),
    "cancelled": ("Cancelled", "✖️", RED),
}
STEPS = ["Checked out", "Paid", "Verified", "Login", "Ordered", "Shipped"]
STEP_DONE = {"awaiting_payment": 1, "payment_sent": 2, "paid": 3, "login_sent": 4, "ordered": 5,
             "shipped": 6, "complete": 6}

intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)
_last_stock_sig = None


# ═════════════════════════ small helpers ═════════════════════════

def now() -> int:
    return int(time.time())


def money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def ts(t, style="f"):
    return f"<t:{int(t)}:{style}>"


def short(name: str) -> str:
    return (name.replace("Pokémon Trading Card Game:", "Pokémon TCG:")
            .replace("Pokemon Trading Card Game:", "Pokémon TCG:")
            .replace("One Piece Trading Card Game:", "One Piece TCG:").strip())


def bar(left: int, total: int) -> str:
    total = max(total, left, 1)
    filled = round(left / total * 10)
    if left and filled == 0:
        filled = 1
    return "▰" * filled + "▱" * (10 - filled)


def urgency(t: int) -> str:
    left = t - now()
    return "🔴" if left < 3600 else "🟠" if left < 6 * 3600 else "🟢"


def parse_money(s: str) -> int:
    s = s.strip().replace("$", "").replace(",", "")
    cents = round(float(s) * 100)
    if cents < 0:
        raise ValueError("negative amount")
    return cents


def parse_time(s: str) -> int:
    """Read a date/time in the store's time zone, e.g. 2026-12-07 10:00 AM or 12/7 10am."""
    s = re.sub(r"\s+", " ", s.strip())
    s = re.sub(r"(?i)\s*([ap])\.?m\.?$", lambda m: " " + m.group(1).upper() + "M", s)
    fmts = ("%Y-%m-%d %H:%M", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %I %p", "%Y-%m-%d %H:%M:%S",
            "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %I %p",
            "%m/%d %H:%M", "%m/%d %I:%M %p", "%m/%d %I %p")
    for fmt in fmts:
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if "%Y" not in fmt:
            dt = dt.replace(year=datetime.now(TZ).year)
        return int(dt.replace(tzinfo=TZ).timestamp())
    raise ValueError(f"couldn't read the time “{s}”. Use e.g. 2026-12-07 10:00 AM")


def is_admin(member) -> bool:
    if member.id in config.ADMIN_IDS:
        return True
    if not isinstance(member, discord.Member):
        return False
    if member.guild.owner_id == member.id:
        return True
    perms = getattr(member, "resolved_permissions", None) or member.guild_permissions
    return perms.administrator or member.guild_permissions.administrator


def is_staff(member) -> bool:
    if is_admin(member):
        return True
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.manage_guild:
        return True
    return any(r.name == config.STAFF_ROLE for r in member.roles)


def staff_role(guild):
    return discord.utils.get(guild.roles, name=config.STAFF_ROLE)


def alert_role(guild):
    return discord.utils.get(guild.roles, name=config.ALERT_ROLE)


def channel_for(key):
    cid = db.get_setting(f"ch:{key}")
    return client.get_channel(int(cid)) if cid else None


def mention_for(key):
    cid = db.get_setting(f"ch:{key}")
    return f"<#{cid}>" if cid else f"#{key}"


def jump(channel_id, message_id=None):
    url = f"https://discord.com/channels/{config.GUILD_ID}/{channel_id}"
    return f"{url}/{message_id}" if message_id else url


def own_shop_channel_id(user_id):
    row = db.q1("SELECT channel_id FROM shop_channels WHERE user_id=?", (user_id,))
    return row["channel_id"] if row else None


# ═════════════════════════ layout building blocks ═════════════════════════

class Screen(discord.ui.LayoutView):
    """A card layout that discord.py doesn't track – clicks go through on_interaction."""

    def is_finished(self) -> bool:
        return True


def screen(*items):
    v = Screen(timeout=None)
    for it in items:
        if it is not None:
            v.add_item(it)
    return v


def T(text):
    return discord.ui.TextDisplay(text)


def sep(big=False, line=True):
    return discord.ui.Separator(visible=line, spacing=discord.SeparatorSpacing.large if big
                                else discord.SeparatorSpacing.small)


def card(*children, color=TEAL):
    return discord.ui.Container(*[c for c in children if c is not None], accent_colour=color)


def row(*buttons):
    return discord.ui.ActionRow(*[b for b in buttons if b is not None])


def btn(label, cid, style=discord.ButtonStyle.secondary, emoji=None, disabled=False):
    return discord.ui.Button(label=label or None, custom_id=cid, style=style, emoji=emoji, disabled=disabled)


def link(label, url, emoji=None):
    return discord.ui.Button(label=label, url=url, style=discord.ButtonStyle.link, emoji=emoji)


P, S, G, D = (discord.ButtonStyle.primary, discord.ButtonStyle.secondary, discord.ButtonStyle.success,
              discord.ButtonStyle.danger)


def nav(uid, current=None):
    n = cart_count(uid)
    return row(
        btn("Home", "nav:home", P if current == "home" else S, "🏠"),
        btn("Shop", "nav:shop", P if current == "shop" else S, "🛍️"),
        btn(f"Cart ({n})" if n else "Cart", "nav:cart", P if current == "cart" else S, "🛒"),
        btn("Orders", "nav:orders", P if current == "orders" else S, "📦"),
        btn("Help", "nav:help", P if current == "help" else S, "❔"),
    )


async def show(inter: discord.Interaction, view):
    """Swap the screen the click came from, or answer a slash command."""
    if inter.message is not None and inter.type in (discord.InteractionType.component,
                                                    discord.InteractionType.modal_submit):
        try:
            await inter.response.edit_message(view=view)
            return
        except discord.HTTPException as e:  # e.g. an old-style message that can't become a card
            log.info("Couldn't edit screen (%s), sending a new one", e)
            if inter.response.is_done():
                return
    private = own_shop_channel_id(inter.user.id) != inter.channel_id
    await inter.response.send_message(view=view, ephemeral=private)


async def deny(inter, text):
    if inter.response.is_done():
        await inter.followup.send(text, ephemeral=True)
    else:
        await inter.response.send_message(text, ephemeral=True)


async def post_or_edit(key, channel, view, mentions=None):
    """Keep one live message per key (info pages, storefront, stock card)."""
    mid = db.get_setting(f"msg:{key}")
    if mid:
        try:
            msg = await channel.fetch_message(int(mid))
            try:
                await msg.edit(view=view)
                return msg
            except discord.HTTPException:
                await msg.delete()  # old embed-style message: replace it
        except discord.NotFound:
            pass
    msg = await channel.send(view=view, allowed_mentions=mentions or discord.AllowedMentions.none())
    db.set_setting(f"msg:{key}", msg.id)
    return msg


# ═════════════════════════ products & stock ═════════════════════════

LIVE_SQL = """
SELECT p.*, COUNT(w.id) AS stock, MIN(w.expires_at) AS next_exp,
       (SELECT COUNT(*) FROM wins w2 WHERE w2.product_id=p.id AND w2.expires_at>?) AS total
FROM products p JOIN wins w ON w.product_id=p.id AND w.status='available' AND w.expires_at>?
WHERE p.active=1 AND p.fee_cents>=0 {extra}
GROUP BY p.id ORDER BY next_exp, p.id
"""


def live_products(query=None):
    t = now()
    rows = db.q(LIVE_SQL.format(extra=""), (t, t))
    if query:
        rows = [r for r in rows if query.lower() in r["name"].lower()]
    return rows


def get_live(pid):
    t = now()
    return db.q1(LIVE_SQL.format(extra="AND p.id=?"), (t, t, pid))


def user_holding(user_id, product_id) -> int:
    row_ = db.q1(
        "SELECT COALESCE(SUM(oi.qty),0) AS n FROM order_items oi JOIN orders o ON o.code=oi.order_code "
        f"WHERE o.user_id=? AND oi.product_id=? AND o.status IN ({','.join('?' * len(ACTIVE_STATUSES))})",
        (user_id, product_id, *ACTIVE_STATUSES))
    return row_["n"]


def cart_qty(user_id, product_id) -> int:
    r = db.q1("SELECT qty FROM carts WHERE user_id=? AND product_id=?", (user_id, product_id))
    return r["qty"] if r else 0


def cart_count(user_id) -> int:
    return db.q1("SELECT COALESCE(SUM(qty),0) AS n FROM carts WHERE user_id=?", (user_id,))["n"]


def check_limit(user_id, p, new_cart_qty):
    """Return a problem string, or None if this cart quantity is allowed."""
    if new_cart_qty > p["stock"]:
        return f"Only {p['stock']} left of **{short(p['name'])}**."
    held = user_holding(user_id, p["id"])
    if held + new_cart_qty > p["per_person_limit"]:
        left = max(0, p["per_person_limit"] - held)
        return f"Limit is {p['per_person_limit']} per person for **{short(p['name'])}** – you can add {left} more."
    return None


def stock_signature():
    return "|".join(f"{p['id']}:{p['stock']}:{p['fee_cents']}:{p['next_exp']}:{p['name']}"
                    for p in live_products())


def hot_products(limit=3):
    t = now()
    rows = db.q("SELECT oi.product_id, SUM(oi.qty) AS n FROM order_items oi JOIN orders o ON o.code=oi.order_code "
                "WHERE o.created_at>? AND o.status NOT IN ('expired','cancelled') GROUP BY oi.product_id "
                "ORDER BY n DESC", (t - 86400,))
    sold = {r["product_id"]: r["n"] for r in rows}
    live = live_products()
    live.sort(key=lambda p: (-sold.get(p["id"], 0), p["next_exp"]))
    return live[:limit], sold


# ═════════════════════════ home screen (also posted when a private shop opens) ═════════════════════════

def home_view(member):
    uid = member.id
    open_orders = db.q1("SELECT COUNT(*) AS n FROM orders WHERE user_id=? AND status IN "
                        "('awaiting_payment','payment_sent','paid','login_sent','ordered','shipped',"
                        "'target_cancelled','refund_requested')", (uid,))["n"]
    credit = db.get_credit(uid)
    hot, sold = hot_products()
    if hot:
        hot_lines = "\n".join(
            f"{urgency(p['next_exp'])} **{short(p['name'])}** · {money(p['fee_cents'])} · {p['stock']} left"
            + (f" · 🔥 {sold[p['id']]} sold today" if sold.get(p["id"]) else "") for p in hot)
    else:
        hot_lines = "Nothing in stock right now – turn on 🔔 Drop Alerts so you hear about the next drop first."
    name = getattr(member, "display_name", "there")
    return screen(
        card(
            T(f"# 🎟️ Hey {name}!\n-# Your private shop · only you and staff can see this channel"),
            T(f"🛒 **{cart_count(uid)}** in cart   ·   📦 **{open_orders}** open order{'s' * (open_orders != 1)}"
              f"   ·   💳 **{money(credit)}** credit"),
            sep(),
            T(f"### 🔥 Hot right now\n{hot_lines}"),
            sep(),
            T(f"-# Pick a win → pay the win fee → get the login → check out on {config.RETAILER}"),
            row(btn("Browse the store", "nav:shop", G, "🛍️")),
            color=TEAL),
        nav(uid, "home"))


# ═════════════════════════ orders ═════════════════════════

def new_code():
    while True:
        code = "SH-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
        if not db.q1("SELECT 1 FROM orders WHERE code=?", (code,)):
            return code


def get_order(code):
    return db.q1("SELECT * FROM orders WHERE code=?", (code.upper(),))


def order_items(code):
    return db.q("SELECT * FROM order_items WHERE order_code=?", (code,))


def order_wins(code, statuses=None):
    sql = "SELECT * FROM wins WHERE order_code=?"
    args = [code]
    if statuses:
        sql += f" AND status IN ({','.join('?' * len(statuses))})"
        args += list(statuses)
    return db.q(sql + " ORDER BY expires_at, id", args)


def items_text(code):
    return "\n".join(f"**{i['qty']}×** {short(i['product_name'])} · {money(i['fee_cents'])} each"
                     for i in order_items(code))


def set_status(code, status, **extra):
    cols = "".join(f", {k}=?" for k in extra)
    db.ex(f"UPDATE orders SET status=?{cols} WHERE code=?", (status, *extra.values(), code))


def set_wins(code, from_statuses, to_status):
    db.ex(f"UPDATE wins SET status=? WHERE order_code=? AND status IN ({','.join('?' * len(from_statuses))})",
          (to_status, code, *from_statuses))


def release_order(order, new_status):
    """Unpaid order ends: accounts go back on sale and any credit is returned."""
    db.conn.execute("UPDATE wins SET status='available', order_code=NULL WHERE order_code=? AND status='reserved'",
                    (order["code"],))
    if order["credit_used"]:
        db.conn.execute("INSERT INTO credits(user_id, cents) VALUES(?, ?) ON CONFLICT(user_id) "
                        "DO UPDATE SET cents=cents+excluded.cents", (order["user_id"], order["credit_used"]))
    db.conn.execute("UPDATE orders SET status=? WHERE code=?", (new_status, order["code"]))
    db.conn.commit()


def progress(status):
    done = STEP_DONE.get(status)
    if done is None:
        return None
    parts = []
    for i, name in enumerate(STEPS):
        dot = "🟢" if i < done else ("🟡" if i == done else "⚪")
        parts.append(f"{dot} {name}")
    return "  ─  ".join(parts)


def order_view(o):
    """The buyer's order card. It updates itself through every step."""
    o = get_order(o["code"])
    c, s = o["code"], o["status"]
    label, emo, color = STATUS.get(s, (s, "•", SLATE))
    prog = progress(s)
    head = f"## 🧾 Order `{c}`\n" + (f"-# {prog}" if prog else f"**{emo} {label}**")
    money_line = f"**Win fee {money(o['due_cents'])}**" + (f" · credit used {money(o['credit_used'])}"
                                                           if o["credit_used"] else "")
    children = [T(head), sep(), T(f"{items_text(c)}\n{money_line}"), sep()]
    rows_ = []
    if s == "awaiting_payment" and not o["pay_method"]:
        children.append(T(f"### Step 2 · Pick how to pay\n⏳ Your wins are held until {ts(o['hold_until'], 't')} "
                          f"({ts(o['hold_until'], 'R')}). You'll pay {config.RETAILER} retail later, after you get the login."))
        rows_.append(row(*[btn(name, f"paym:{c}:{key}", P) for key, (name, _) in config.PAYMENT_METHODS.items()]))
        rows_.append(row(btn("Cancel order", f"ordcancel:{c}", D)))
    elif s == "awaiting_payment":
        name, handle = config.PAYMENT_METHODS[o["pay_method"]]
        children.append(T(f"### Step 2 · Send the win fee\n# {money(o['due_cents'])}\nto **{name}**\n```\n{handle}\n```\n"
                          f"-# Put `{c}` in the note · ⏳ hold ends {ts(o['hold_until'], 'R')}"))
        rows_.append(row(btn("I've sent the payment", f"sent:{c}", G, "✅"),
                         btn("Change method", f"chg:{c}", S)))
        rows_.append(row(btn("Cancel order", f"ordcancel:{c}", D)))
    elif s == "payment_sent":
        children.append(T(f"### 🔎 Checking your payment\nStaff are matching your {config.PAYMENT_METHODS.get(o['pay_method'], ('payment',))[0]} "
                          f"payment from **{o['paid_from']}**. Usually within the hour – you'll be pinged."))
    elif s == "paid":
        children.append(T("### ✅ Payment verified\nYour account login is on its way – you'll be pinged here."))
    elif s == "login_sent":
        dl = f" by **{ts(o['login_deadline'])}** ({ts(o['login_deadline'], 'R')})" if o["login_deadline"] else ""
        children.append(T(f"### 🔑 Your turn – check out on {config.RETAILER}{dl}\nUse your own card and address. "
                          f"Then remove them from the account and tap the button below."))
        rows_.append(row(btn(f"I placed my {config.RETAILER} order", f"placed:{c}", G, "📦")))
    elif s == "ordered":
        children.append(T(f"### 📦 Ordered\n{config.RETAILER} order **{o['target_order'] or '—'}**. "
                          f"We'll update this card when it ships. If {config.RETAILER} cancels, tell us here."))
    elif s == "shipped":
        trk = f"\nTracking: `{o['tracking']}`" if o["tracking"] else ""
        children.append(T(f"### 🚚 Shipped\n{config.RETAILER} order **{o['target_order'] or '—'}** is on its way.{trk}"))
    elif s == "complete":
        children.append(T(f"### 🎉 All done\nEnjoy your pull! A quick vouch in {mention_for('vouches')} helps a lot."))
    elif s == "target_cancelled":
        left = config.MAX_REPLACEMENTS - o["replacements"]
        children.append(T(f"### ⚠️ {config.RETAILER} cancelled this order\nPick a **new account** "
                          f"({left} replacement{'s' * (left != 1)} left) or a **refund** of {money(o['due_cents'])}."))
        rows_.append(row(btn("New account", f"repl:{c}", P, "🔁"), btn("Refund", f"refund:{c}", S, "↩️")))
    elif s == "refund_requested":
        children.append(T(f"### ↩️ Refund requested\nStaff will send {money(o['due_cents'])} back and confirm here."))
    elif s == "refunded":
        children.append(T(f"### ↩️ Refunded\nWe sent {money(o['due_cents'])} back."))
    elif s == "credited":
        children.append(T(f"### 💳 Store credit issued\n{money(o['due_cents'] + o['credit_used'])} credit – used "
                          f"automatically at your next checkout."))
    elif s == "expired":
        children.append(T("### ⌛ Hold ended\nThis order wasn't paid in time, so the wins went back on sale."))
    elif s == "cancelled":
        children.append(T("### ✖️ Cancelled\nNothing was charged. The wins went back on sale."))
    return screen(card(*children, *rows_, color=color))


def staff_view(o):
    """The order's card in #order-queue."""
    o = get_order(o["code"])
    c, s = o["code"], o["status"]
    label, emo, color = STATUS.get(s, (s, "•", SLATE))
    accts = order_wins(c)
    acct_lines = "\n".join(f"`{w['email'] or 'no email'}` · {w['status']} · exp {ts(w['expires_at'], 'R')}"
                           for w in accts[:10]) or "—"
    info = (f"Buyer <@{o['user_id']}> · {money(o['due_cents'])}"
            + (f" (+{money(o['credit_used'])} credit)" if o["credit_used"] else "")
            + (f"\nPaid with **{config.PAYMENT_METHODS.get(o['pay_method'], (o['pay_method'],))[0]}** from "
               f"**{o['paid_from']}**" if o["paid_from"] else "")
            + f"\nReplacements {o['replacements']}/{config.MAX_REPLACEMENTS}"
            + (f" · {config.RETAILER} order **{o['target_order']}**" if o["target_order"] else ""))
    children = [T(f"## {emo} `{c}` · {label}\n-# placed {ts(o['created_at'])}"), sep(),
                T(f"{items_text(c)}\n{info}"), T(f"**Accounts**\n{acct_lines}")]
    acts = []
    if s == "payment_sent":
        acts = [btn("Verify payment", f"sverify:{c}", G, "✅"), btn("Not found", f"sreject:{c}", D)]
    elif s == "paid":
        acts = [btn("Send login", f"slogin:{c}", P, "🔑")]
    elif s in ("login_sent", "ordered", "shipped"):
        acts = [btn("Mark complete", f"sdone:{c}", G), btn(f"{config.RETAILER} cancelled", f"stcancel:{c}", D),
                btn("Buyer's fault → credit", f"sbuyerfail:{c}", S)]
    elif s == "refund_requested":
        acts = [btn("Mark refunded", f"srefunded:{c}", G, "↩️")]
    if s in ("awaiting_payment", "payment_sent"):
        acts.append(btn("Cancel order", f"scancel:{c}", S))
    goto = link("Shop channel", jump(o["channel_id"], o["order_msg_id"]), "↗️") if o["channel_id"] else None
    children.append(row(*acts, goto) if (acts or goto) else None)
    return screen(card(*children, color=color))


# ═════════════════════════ cards in channels ═════════════════════════

async def get_or_create_shop(member: discord.Member):
    guild = member.guild
    cid = own_shop_channel_id(member.id)
    if cid:
        ch = guild.get_channel(cid)
        if ch:
            return ch
    cat_id = db.get_setting("cat:orders")
    category = guild.get_channel(int(cat_id)) if cat_id else None
    role = staff_role(guild)
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                            attach_files=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True,
                                              read_message_history=True, manage_channels=True),
    }
    if role:
        overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
    slug = re.sub(r"[^a-z0-9-]", "", member.display_name.lower().replace(" ", "-"))[:20] or str(member.id)
    ch = await guild.create_text_channel(f"shop-{slug}", category=category, overwrites=overwrites,
                                         topic=f"Private shop for {member.display_name}")
    db.ex("INSERT INTO shop_channels(user_id, channel_id) VALUES(?, ?) "
          "ON CONFLICT(user_id) DO UPDATE SET channel_id=excluded.channel_id", (member.id, ch.id))
    await ch.send(view=home_view(member))
    return ch


async def order_channel(o):
    ch = client.get_channel(o["channel_id"]) if o["channel_id"] else None
    if ch is None:
        guild = client.get_guild(config.GUILD_ID)
        member = guild.get_member(o["user_id"]) or await guild.fetch_member(o["user_id"])
        ch = await get_or_create_shop(member)
        db.ex("UPDATE orders SET channel_id=? WHERE code=?", (ch.id, o["code"]))
    return ch


async def _upsert(channel, msg_id, view, column, code, mentions=None):
    if msg_id:
        try:
            msg = channel.get_partial_message(msg_id)
            await msg.edit(view=view)
            return msg_id
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            log.warning("Couldn't edit card for %s: %s", code, e)
            return msg_id
    msg = await channel.send(view=view, allowed_mentions=mentions or discord.AllowedMentions.none())
    db.ex(f"UPDATE orders SET {column}=? WHERE code=?", (msg.id, code))
    return msg.id


async def refresh_order_card(o):
    o = get_order(o["code"])
    ch = await order_channel(o)
    await _upsert(ch, o["order_msg_id"], order_view(o), "order_msg_id", o["code"])


async def refresh_queue_card(o):
    o = get_order(o["code"])
    ch = channel_for("queue")
    if ch is not None:
        await _upsert(ch, o["queue_msg_id"], staff_view(o), "queue_msg_id", o["code"])


async def refresh_cards(o):
    for fn in (refresh_order_card, refresh_queue_card):
        try:
            await fn(o)
        except discord.HTTPException as e:
            log.warning("Card refresh failed for %s: %s", o["code"], e)


async def ping_buyer(o, text):
    """Card edits don't notify anyone, so send a one-line ping with a link to the card."""
    o = get_order(o["code"])
    ch = await order_channel(o)
    where = f" · [view order]({jump(ch.id, o['order_msg_id'])})" if o["order_msg_id"] else ""
    await ch.send(f"🔔 <@{o['user_id']}> **{o['code']}** · {text}{where}",
                  allowed_mentions=discord.AllowedMentions(users=True))


async def ping_staff(o, text):
    o = get_order(o["code"])
    ch = channel_for("queue")
    if ch is None:
        return
    role = staff_role(ch.guild)
    where = f" · [card]({jump(ch.id, o['queue_msg_id'])})" if o["queue_msg_id"] else ""
    await ch.send(f"🔔 {role.mention if role else 'Staff'} **{o['code']}** · {text}{where}",
                  allowed_mentions=discord.AllowedMentions(roles=[role] if role else False))


async def after_change(inter, o):
    """Answer the click by redrawing the card it came from, then sync the other card."""
    o = get_order(o["code"])
    mid = inter.message.id if inter.message else None
    if mid and mid == o["order_msg_id"]:
        await inter.response.edit_message(view=order_view(o))
        await refresh_queue_card(o)
    elif mid and mid == o["queue_msg_id"]:
        await inter.response.edit_message(view=staff_view(o))
        await refresh_order_card(o)
    else:
        if not inter.response.is_done():
            await inter.response.send_message(f"Updated **{o['code']}**.", ephemeral=True)
        await refresh_cards(o)


def stock_view():
    prods = live_products()
    total = sum(p["stock"] for p in prods)
    if prods:
        lines = [f"{urgency(p['next_exp'])} **{short(p['name'])}** — {money(p['fee_cents'])}\n"
                 f"-# `{bar(p['stock'], p['total'])}` {p['stock']} left · win expires {ts(p['next_exp'], 'R')}"
                 for p in prods[:18]]
        if len(prods) > 18:
            lines.append(f"…and {len(prods) - 18} more in the store")
        body = "\n".join(lines)
    else:
        body = "Sold out for now. Turn on 🔔 Drop Alerts to hear about the next drop first."
    return screen(card(
        T(f"## 📦 In stock now · {total} win{'s' * (total != 1)}\n-# Live – updates as wins sell and expire"),
        sep(), T(body), sep(),
        T(f"-# 🟢 6h+ left · 🟠 under 6h · 🔴 under 1h · prices are win fees – {config.RETAILER} ships to you"),
        row(btn("Shop now", "browse_store", G, "🛍️"), btn("Drop alerts on / off", "alerts", S, "🔔")),
        color=ORANGE))


async def refresh_stock():
    global _last_stock_sig
    ch = channel_for("drops")
    if ch is None:
        return
    try:
        await post_or_edit("stock", ch, stock_view())
        _last_stock_sig = stock_signature()
    except discord.HTTPException as e:
        log.warning("Couldn't update stock card: %s", e)
