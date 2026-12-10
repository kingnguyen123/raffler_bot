"""Everything a buyer clicks or types: home, store, search, cart, checkout, their order card and
the buyer slash commands. Buttons are listed in HANDLERS at the bottom; bot.py routes clicks here."""
import discord

import config
from database import db
import texts
from common import (
    after_change, alert_role, bar, btn, card, cart_count, cart_qty, CART_ROWS, check_limit, D, deny, G,
    get_live, get_or_create_shop, get_order, GREEN, GUILD, home_view, is_staff, jump, link, live_products,
    mention_for, money, nav, new_code, now, ORANGE, order_items, order_view, P, PAGE_SIZE, ping_staff,
    refresh_queue_card, refresh_stock, release_order, row, S, screen, sep, set_status, set_wins, short, show,
    SLATE, STATUS, T, TEAL, tree, ts, urgency, user_holding,
)


# ═════════════════════════ buyer screens ═════════════════════════

search_filters: dict[int, str] = {}


def product_card(p, uid, page):
    in_cart = cart_qty(uid, p["id"])
    held = user_holding(uid, p["id"])
    can_add = in_cart + 1 <= p["stock"] and held + in_cart + 1 <= p["per_person_limit"]
    hot = " · 🔥 **Almost gone**" if p["stock"] <= 5 else ""
    text = (f"### 🎟️ No. {p['id']:03d} · {short(p['name'])}\n"
            f"## {money(p['fee_cents'])}\n"
            f"-# win fee · plus {config.RETAILER} retail when you check out\n"
            f"`{bar(p['stock'], p['total'])}` **{p['stock']} left**{hot}\n"
            f"{urgency(p['next_exp'])} Win expires {ts(p['next_exp'], 'R')} · limit {p['per_person_limit']} per person"
            + (f"\n🛒 **{in_cart} in your cart**" if in_cart else ""))
    add = btn("Add" if can_add else ("Limit reached" if in_cart or held else "Sold out"), f"add:{p['id']}:{page}",
              G if can_add else S, "➕" if can_add else None, disabled=not can_add)
    if p["image_url"]:
        return card(discord.ui.Section(T(text), accessory=discord.ui.Thumbnail(p["image_url"])), row(add),
                    color=ORANGE)
    return card(discord.ui.Section(T(text), accessory=add), color=ORANGE)


def store_view(uid, page=0, flash=None):
    query = search_filters.get(uid)
    prods = live_products(query)
    pages = max(1, -(-len(prods) // PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    chunk = prods[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    wins = sum(p["stock"] for p in prods)
    scope = f"Results for “{query}”" if query else f"{len(prods)} product{'s' * (len(prods) != 1)} · {wins} wins"
    head = f"# 🛍️ The Store\n-# {scope} · page {page + 1} of {pages} · prices are win fees"
    if flash:
        head += f"\n{flash}"
    items = [card(T(head), color=TEAL)]
    if not prods:
        items.append(card(T("Nothing matches that search." if query else
                            "Sold out for now. Turn on 🔔 Drop Alerts in the drops channel to hear about the next drop."),
                          color=SLATE))
    items += [product_card(p, uid, page) for p in chunk]
    items.append(row(
        btn("Prev", f"browse:{page - 1}", S, "◀️", disabled=page == 0),
        btn("Next", f"browse:{page + 1}", S, "▶️", disabled=page >= pages - 1),
        btn("Search", "nav:search", S, "🔎"),
        btn("Clear search", "clearf", S, disabled=not query),
        btn("Go to cart", "nav:cart", P, "🛒", disabled=cart_count(uid) == 0)))
    items.append(nav(uid, "shop"))
    return screen(*items)


def cart_lines(uid):
    return db.q("SELECT c.product_id, c.qty, p.name, p.fee_cents FROM carts c JOIN products p ON p.id=c.product_id "
                "WHERE c.user_id=? ORDER BY p.id", (uid,))


def cart_view(uid, flash=None):
    lines = cart_lines(uid)
    credit = db.get_credit(uid)
    head = "# 🛒 Your cart" + (f"\n{flash}" if flash else "")
    if not lines:
        return screen(card(T(head), T("It's empty. Head to the store and tap **Add** on a win."),
                           row(btn("Browse the store", "nav:shop", G, "🛍️")), color=TEAL), nav(uid, "cart"))
    children = [T(head)]
    extra = []
    for i, r in enumerate(lines):
        p = get_live(r["product_id"])
        exp = f" · {urgency(p['next_exp'])} expires {ts(p['next_exp'], 'R')}" if p else " · ⚠️ no longer available"
        txt = f"**{r['qty']}×** {short(r['name'])}\n-# {money(r['fee_cents'])} each{exp}"
        if i < CART_ROWS:
            plus_ok = p is not None and check_limit(uid, p, r["qty"] + 1) is None
            children.append(discord.ui.Section(T(txt), accessory=btn("Remove", f"crem:{r['product_id']}", D)))
            children.append(row(btn("", f"cdec:{r['product_id']}", S, "➖"),
                                btn("", f"cinc:{r['product_id']}", S, "➕", disabled=not plus_ok)))
        else:
            extra.append(txt.replace("\n-# ", " · "))
    subtotal = sum(r["qty"] * r["fee_cents"] for r in lines)
    use = min(credit, subtotal)
    summary = ""
    if extra:
        summary += "\n".join(extra) + "\n\n"
    summary += f"Subtotal **{money(subtotal)}**"
    if use:
        summary += f"  ·  Credit −{money(use)}"
    summary += f"\n## Due at checkout: {money(subtotal - use)}\n-# Win fees only – you pay {config.RETAILER} retail " \
               f"yourself later. Nothing is held until you check out."
    children += [sep(), T(summary), row(btn("Check out", "checkout", G, "✅"), btn("Empty cart", "cartempty", D))]
    return screen(card(*children, color=TEAL), nav(uid, "cart"))


def orders_view(uid):
    rows_ = db.q("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 12", (uid,))
    if rows_:
        lines = []
        for o in rows_:
            label, emo, _ = STATUS.get(o["status"], (o["status"], "•", SLATE))
            where = f" · [open]({jump(o['channel_id'], o['order_msg_id'])})" if o["order_msg_id"] else ""
            lines.append(f"{emo} `{o['code']}` · {money(o['due_cents'])} · {label} · {ts(o['created_at'], 'd')}{where}")
        body = "\n".join(lines)
    else:
        body = "No orders yet. Your first one will show up here."
    credit = db.get_credit(uid)
    if credit:
        body += f"\n\n💳 Store credit: **{money(credit)}** – used automatically at checkout."
    return screen(card(T("# 📦 Your orders"), T(body), color=TEAL), nav(uid, "orders"))


def help_view(uid):
    title, body = texts.info_page("help", mention_for)
    return screen(card(T(f"# {title}"), T(body), color=TEAL), nav(uid, "help"))


def allocate(code, product_id, qty, status):
    """Give an order the soonest-expiring available accounts. Returns how many were assigned."""
    ids = [r["id"] for r in db.q("SELECT id FROM wins WHERE product_id=? AND status='available' AND expires_at>? "
                                 "ORDER BY expires_at, id LIMIT ?", (product_id, now(), qty))]
    if ids:
        db.conn.execute(f"UPDATE wins SET status=?, order_code=? WHERE id IN ({','.join('?' * len(ids))})",
                        (status, code, *ids))
    return len(ids)


def checkout(user_id, channel_id):
    """Turn the cart into an order. Returns (code, None) or (None, problem)."""
    rows_ = cart_lines(user_id)
    if not rows_:
        return None, "Your cart is empty."
    problems = []
    for r in rows_:
        p = get_live(r["product_id"])
        if p is None:
            db.ex("DELETE FROM carts WHERE user_id=? AND product_id=?", (user_id, r["product_id"]))
            problems.append(f"**{short(r['name'])}** sold out or expired, so it was removed.")
            continue
        err = check_limit(user_id, p, r["qty"])
        if err:
            problems.append(err)
    if problems:
        return None, "\n".join(problems)

    t = now()
    code = new_code()
    total = sum(r["qty"] * r["fee_cents"] for r in rows_)
    credit = min(db.get_credit(user_id), total)
    due = total - credit
    status = "awaiting_payment" if due > 0 else "paid"
    # No awaits in here, so nobody else can grab the same accounts in between.
    for r in rows_:
        allocate(code, r["product_id"], r["qty"], "reserved" if due > 0 else "sold")
        db.conn.execute("INSERT INTO order_items(order_code, product_id, product_name, fee_cents, qty) "
                        "VALUES(?,?,?,?,?)", (code, r["product_id"], r["name"], r["fee_cents"], r["qty"]))
    db.conn.execute("INSERT INTO orders(code, user_id, channel_id, status, total_cents, credit_used, due_cents, "
                    "created_at, hold_until) VALUES(?,?,?,?,?,?,?,?,?)",
                    (code, user_id, channel_id, status, total, credit, due, t, t + config.HOLD_MINUTES * 60))
    if credit:
        db.conn.execute("UPDATE credits SET cents=cents-? WHERE user_id=?", (credit, user_id))
    db.conn.execute("DELETE FROM carts WHERE user_id=?", (user_id,))
    db.conn.commit()
    return code, None


# ═════════════════════════ modals ═════════════════════════

class SearchModal(discord.ui.Modal, title="Search the store"):
    query = discord.ui.TextInput(label="Product name", placeholder="e.g. Elite Trainer Box", max_length=60)

    async def on_submit(self, inter):
        search_filters[inter.user.id] = str(self.query.value).strip()
        await show(inter, store_view(inter.user.id))


class PaidFromModal(discord.ui.Modal):
    def __init__(self, code, method):
        name = config.PAYMENT_METHODS[method][0]
        super().__init__(title=f"Paid with {name}")
        self.code = code
        self.paid_from = discord.ui.TextInput(label="Name or account you paid from",
                                              placeholder=f"Your {name} name, tag or email", max_length=100)
        self.add_item(self.paid_from)

    async def on_submit(self, inter):
        o = get_order(self.code)
        if not o or o["status"] != "awaiting_payment":
            return await deny(inter, "This order isn't waiting for payment any more.")
        set_status(self.code, "payment_sent", paid_from=str(self.paid_from.value).strip())
        await after_change(inter, o)
        await ping_staff(o, f"payment sent – {money(o['due_cents'])} via "
                            f"{config.PAYMENT_METHODS[o['pay_method']][0]}. Please verify.")


class TargetOrderModal(discord.ui.Modal):
    def __init__(self, code):
        super().__init__(title=f"{config.RETAILER} order · {code}")
        self.code = code
        self.number = discord.ui.TextInput(label=f"{config.RETAILER} order number", max_length=40)
        self.add_item(self.number)

    async def on_submit(self, inter):
        o = get_order(self.code)
        if not o or o["status"] not in ("login_sent", "ordered"):
            return await deny(inter, "This order can't be updated right now.")
        set_status(self.code, "ordered", target_order=str(self.number.value).strip())
        set_wins(self.code, ("sold",), "used")
        await after_change(inter, o)


# ═════════════════════════ button handlers: shopping ═════════════════════════

async def h_nav(inter, args):
    uid, what = inter.user.id, args[0]
    if what == "home":
        await show(inter, home_view(inter.user))
    elif what in ("shop", "browse"):
        await show(inter, store_view(uid))
    elif what == "search":
        await inter.response.send_modal(SearchModal())
    elif what == "cart":
        await show(inter, cart_view(uid))
    elif what == "orders":
        await show(inter, orders_view(uid))
    elif what == "help":
        await show(inter, help_view(uid))


async def h_browse(inter, args):
    await show(inter, store_view(inter.user.id, int(args[0])))


async def h_clearf(inter, args):
    search_filters.pop(inter.user.id, None)
    await show(inter, store_view(inter.user.id))


async def h_add(inter, args):
    uid, pid, page = inter.user.id, int(args[0]), int(args[1]) if len(args) > 1 else 0
    p = get_live(pid)
    if p is None:
        return await show(inter, store_view(uid, page, "⚠️ That win just sold out."))
    new_qty = cart_qty(uid, pid) + 1
    err = check_limit(uid, p, new_qty)
    if err:
        return await show(inter, store_view(uid, page, f"⚠️ {err}"))
    db.ex("INSERT INTO carts(user_id, product_id, qty) VALUES(?,?,?) ON CONFLICT(user_id, product_id) "
          "DO UPDATE SET qty=excluded.qty", (uid, pid, new_qty))
    await show(inter, store_view(uid, page, f"✅ Added **{short(p['name'])}** · {new_qty} in cart"))


async def h_cinc(inter, args):
    uid, pid = inter.user.id, int(args[0])
    p = get_live(pid)
    if p is None:
        return await show(inter, cart_view(uid, "⚠️ That win isn't available any more."))
    err = check_limit(uid, p, cart_qty(uid, pid) + 1)
    if err:
        return await show(inter, cart_view(uid, f"⚠️ {err}"))
    db.ex("UPDATE carts SET qty=qty+1 WHERE user_id=? AND product_id=?", (uid, pid))
    await show(inter, cart_view(uid))


async def h_cdec(inter, args):
    uid, pid = inter.user.id, int(args[0])
    if cart_qty(uid, pid) <= 1:
        db.ex("DELETE FROM carts WHERE user_id=? AND product_id=?", (uid, pid))
    else:
        db.ex("UPDATE carts SET qty=qty-1 WHERE user_id=? AND product_id=?", (uid, pid))
    await show(inter, cart_view(uid))


async def h_crem(inter, args):
    db.ex("DELETE FROM carts WHERE user_id=? AND product_id=?", (inter.user.id, int(args[0])))
    await show(inter, cart_view(inter.user.id, "Removed."))


async def h_cartempty(inter, args):
    db.ex("DELETE FROM carts WHERE user_id=?", (inter.user.id,))
    await show(inter, cart_view(inter.user.id, "Cart emptied."))


async def h_checkout(inter, args):
    member = inter.user
    if not isinstance(member, discord.Member):
        return await deny(inter, "Check out inside the server.")
    ch = await get_or_create_shop(member)
    code, problem = checkout(member.id, ch.id)
    if problem:
        return await show(inter, cart_view(member.id, f"⚠️ {problem}"))
    o = get_order(code)
    msg = await ch.send(view=order_view(o))
    db.ex("UPDATE orders SET order_msg_id=? WHERE code=?", (msg.id, code))
    await show(inter, screen(card(
        T(f"# ✅ Order placed\nYour order card `{code}` is ready – pick how to pay there."),
        row(link("Go to my order", msg.jump_url, "🧾")), color=GREEN), nav(member.id)))
    await refresh_queue_card(o)
    if o["status"] == "paid":  # fully covered by store credit
        await ping_staff(o, "paid with store credit – please send the login.")
    await refresh_stock()


# ═════════════════════════ button handlers: order card ═════════════════════════

async def own_order(inter, code):
    o = get_order(code)
    if not o:
        await deny(inter, "Order not found.")
        return None
    if o["user_id"] != inter.user.id and not is_staff(inter.user):
        await deny(inter, "That's not your order.")
        return None
    return o


async def h_paym(inter, args):
    o = await own_order(inter, args[0])
    if not o:
        return
    if o["status"] != "awaiting_payment" or args[1] not in config.PAYMENT_METHODS:
        return await after_change(inter, o)
    db.ex("UPDATE orders SET pay_method=? WHERE code=?", (args[1], o["code"]))
    await after_change(inter, o)


async def h_chg(inter, args):
    o = await own_order(inter, args[0])
    if not o:
        return
    if o["status"] == "awaiting_payment":
        db.ex("UPDATE orders SET pay_method=NULL WHERE code=?", (o["code"],))
    await after_change(inter, o)


async def h_sent(inter, args):
    o = await own_order(inter, args[0])
    if not o:
        return
    if o["status"] != "awaiting_payment" or not o["pay_method"]:
        return await after_change(inter, o)
    await inter.response.send_modal(PaidFromModal(o["code"], o["pay_method"]))


async def h_ordcancel(inter, args):
    o = await own_order(inter, args[0])
    if not o:
        return
    if o["status"] != "awaiting_payment":
        return await deny(inter, "Only unpaid orders can be cancelled here. Type in this channel for help.")
    release_order(o, "cancelled")
    await after_change(inter, o)
    await refresh_stock()


async def h_placed(inter, args):
    o = await own_order(inter, args[0])
    if o:
        await inter.response.send_modal(TargetOrderModal(o["code"]))


async def h_repl(inter, args):
    o = await own_order(inter, args[0])
    if not o:
        return
    if o["status"] != "target_cancelled":
        return await after_change(inter, o)
    items = order_items(o["code"])
    short_of = [i for i in items
                if (db.q1("SELECT COUNT(*) AS n FROM wins WHERE product_id=? AND status='available' AND expires_at>?",
                          (i["product_id"], now()))["n"] < i["qty"])]
    if short_of:
        return await deny(inter, f"No replacement accounts left for **{short(short_of[0]['product_name'])}** right now. "
                                 f"You can pick **Refund**, or wait and try again after the next drop.")
    for i in items:
        allocate(o["code"], i["product_id"], i["qty"], "sold")
    db.conn.commit()
    set_status(o["code"], "paid", replacements=o["replacements"] + 1, target_order=None, tracking=None)
    await after_change(inter, o)
    await ping_staff(o, "buyer picked a **new account** – new accounts are assigned, please send the login.")
    await refresh_stock()


async def h_refund(inter, args):
    o = await own_order(inter, args[0])
    if not o:
        return
    if o["status"] != "target_cancelled":
        return await after_change(inter, o)
    set_status(o["code"], "refund_requested")
    await after_change(inter, o)
    await ping_staff(o, f"buyer wants a **refund** of {money(o['due_cents'])}.")


async def h_order(inter, args):  # "View order" links from older messages
    o = await own_order(inter, args[0])
    if o:
        await inter.response.send_message(view=order_view(o), ephemeral=True)


async def h_ordref(inter, args):
    o = await own_order(inter, args[0])
    if o:
        await after_change(inter, o)


async def h_browse_store(inter, args):
    if not isinstance(inter.user, discord.Member):
        return await deny(inter, "Use this inside the server.")
    await inter.response.defer(ephemeral=True, thinking=True)
    ch = await get_or_create_shop(inter.user)
    await inter.followup.send(f"🛍️ Your private shop is {ch.mention}.", ephemeral=True)


async def h_alerts(inter, args):
    role = alert_role(inter.guild)
    if not role:
        return await deny(inter, "The Drop Alerts role doesn't exist yet. Ask staff to run /setup.")
    if role in inter.user.roles:
        await inter.user.remove_roles(role, reason="Drop alerts off")
        await inter.response.send_message("🔕 Drop alerts are **off**.", ephemeral=True)
    else:
        await inter.user.add_roles(role, reason="Drop alerts on")
        await inter.response.send_message("🔔 Drop alerts are **on** – you'll be pinged once per drop.",
                                          ephemeral=True)


# ═════════════════════════ slash commands: buyers ═════════════════════════

@tree.command(name="shop", description="Open your private shop", guild=GUILD)
async def cmd_shop(inter: discord.Interaction):
    await h_browse_store(inter, [])


@tree.command(name="search", description="Find wins by name", guild=GUILD)
async def cmd_search(inter: discord.Interaction, query: str):
    search_filters[inter.user.id] = query.strip()
    await show(inter, store_view(inter.user.id))


@tree.command(name="cart", description="Your cart", guild=GUILD)
async def cmd_cart(inter: discord.Interaction):
    await show(inter, cart_view(inter.user.id))


@tree.command(name="checkout", description="Check out your cart", guild=GUILD)
async def cmd_checkout(inter: discord.Interaction):
    await h_checkout(inter, [])


@tree.command(name="orders", description="Your orders", guild=GUILD)
async def cmd_orders(inter: discord.Interaction):
    await show(inter, orders_view(inter.user.id))


@tree.command(name="order", description="One order by its code, e.g. SH-AB12CD34", guild=GUILD)
async def cmd_order(inter: discord.Interaction, code: str):
    o = await own_order(inter, code.strip())
    if o:
        await inter.response.send_message(view=order_view(o), ephemeral=True)


@tree.command(name="credits", description="Your store credit", guild=GUILD)
async def cmd_credits(inter: discord.Interaction):
    await inter.response.send_message(f"💳 Your store credit: **{money(db.get_credit(inter.user.id))}**",
                                      ephemeral=True)


# custom_id prefix → handler. Keep these names: buttons already posted on Discord use them.
HANDLERS = {
    "nav": h_nav,
    "browse": h_browse,
    "clearf": h_clearf,
    "add": h_add,
    "cinc": h_cinc,
    "cdec": h_cdec,
    "crem": h_crem,
    "cartempty": h_cartempty,
    "checkout": h_checkout,
    "paym": h_paym,
    "pay": h_paym,
    "chg": h_chg,
    "sent": h_sent,
    "ordcancel": h_ordcancel,
    "placed": h_placed,
    "repl": h_repl,
    "refund": h_refund,
    "order": h_order,
    "ordref": h_ordref,
    "browse_store": h_browse_store,
    "alerts": h_alerts,
}
