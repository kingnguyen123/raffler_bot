"""Buyer screens. They read from the repo but never change anything."""
import discord

from raffler import config
from raffler.shared import address, mail_codes, orders, sellers, stock, texts
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND, LiveProduct, Order
from raffler.shared.ui import (CART_ROWS, D, G, GREEN, ORANGE, P, PAGE_SIZE, S, SLATE, STATUS, TEAL, T, btn, card,
                               items_text, jump, link, mention_for, nav, row, screen, sep, ts, when_text)
from raffler.shared.util import bar, money, short, urgency


def _nav(uid: int, current: str | None):
    return nav(uid, current, repo.cart_count(uid))


# ═════════════════════════ home ═════════════════════════

def home_view(member) -> discord.ui.LayoutView:
    uid = member.id
    open_orders = repo.open_order_count(uid)
    credit = repo.get_credit(uid)
    hot, sold = stock.hot_products()
    if hot:
        hot_lines = "\n".join(
            f"{'📦' if p.kind == IN_HAND else urgency(p.next_exp)} **{short(p.name)}** · {money(p.fee_cents)} · {p.stock} left"
            + (f" · 🔥 {sold[p.id]} sold today" if sold.get(p.id) else "") for p in hot)
    else:
        hot_lines = "Nothing in stock right now – turn on 🔔 Drop Alerts so you hear about the next drop first."
    name = getattr(member, "display_name", "there")
    return screen(
        card(
            T(f"# 🎟️ Hey {name}!\n-# Only you can see this · your orders get a private thread"),
            T(f"🛒 **{repo.cart_count(uid)}** in cart   ·   📦 **{open_orders}** open order{'s' * (open_orders != 1)}"
              f"   ·   💳 **{money(credit)}** credit"),
            sep(),
            T(f"### 🔥 Hot right now\n{hot_lines}"),
            sep(),
            T(f"-# Pick a win → pay the win fee → get the login → check out on {config.RETAILER}"),
            row(btn("Browse the store", "nav:browse", G, "🛍️")),
            color=TEAL),
        _nav(uid, "home"))


# ═════════════════════════ store ═════════════════════════

def product_card(p: LiveProduct, uid: int, page: int) -> discord.ui.Container:
    in_cart = repo.cart_qty(uid, p.id)
    held = repo.user_holding(uid, p.id)
    can_add = in_cart + 1 <= p.stock and held + in_cart + 1 <= p.per_person_limit
    hot = " · 🔥 **Almost gone**" if p.stock <= 5 else ""
    if p.kind == IN_HAND:
        icon, price_note = "📦", "-# price includes shipping · ships to your address"
    else:
        icon, price_note = "🎟️", f"-# win fee · plus {config.RETAILER} retail when you check out"
    text = (f"### {icon} No. {p.id:03d} · {short(p.name)}\n"
            f"## {money(p.fee_cents)}\n"
            f"{price_note}\n"
            f"`{bar(p.stock, p.total)}` **{p.stock} left**{hot}\n"
            f"{when_text(p.kind, p.next_exp).capitalize()} · limit {p.per_person_limit} per person"
            + (f"\n🛒 **{in_cart} in your cart**" if in_cart else ""))
    add = btn("Add" if can_add else ("Limit reached" if in_cart or held else "Sold out"), f"add:{p.id}:{page}",
              G if can_add else S, "➕" if can_add else None, disabled=not can_add)
    if p.image_url:
        return card(discord.ui.Section(T(text), accessory=discord.ui.Thumbnail(p.image_url)), row(add), color=ORANGE)
    return card(discord.ui.Section(T(text), accessory=add), color=ORANGE)


def store_view(uid: int, page: int = 0, flash: str | None = None, query: str | None = None):
    prods = stock.live_products(query)
    pages = max(1, -(-len(prods) // PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    chunk = prods[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    wins = sum(p.stock for p in prods)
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
        btn("Go to cart", "nav:cart:go", P, "🛒", disabled=repo.cart_count(uid) == 0)))
    items.append(_nav(uid, "shop"))
    return screen(*items)


# ═════════════════════════ cart ═════════════════════════

def cart_view(uid: int, flash: str | None = None):
    lines = repo.cart_lines(uid)
    credit = repo.get_credit(uid)
    head = "# 🛒 Your cart" + (f"\n{flash}" if flash else "")
    if not lines:
        return screen(card(T(head), T("It's empty. Head to the store and tap **Add** on a win."),
                           row(btn("Browse the store", "nav:browse", G, "🛍️")), color=TEAL), _nav(uid, "cart"))
    children = [T(head)]
    extra = []
    for i, line in enumerate(lines):
        p = stock.get_live(line.product_id)
        exp = f" · {when_text(p.kind, p.next_exp)}" if p else " · ⚠️ no longer available"
        txt = f"**{line.qty}×** {short(line.name)}\n-# {money(line.fee_cents)} each{exp}"
        if i < CART_ROWS:
            plus_ok = p is not None and stock.check_limit(uid, p, line.qty + 1) is None
            children.append(discord.ui.Section(T(txt), accessory=btn("Remove", f"crem:{line.product_id}", D)))
            children.append(row(btn("", f"cdec:{line.product_id}", S, "➖"),
                                btn("", f"cinc:{line.product_id}", S, "➕", disabled=not plus_ok)))
        else:
            extra.append(txt.replace("\n-# ", " · "))
    subtotal = sum(line.qty * line.fee_cents for line in lines)
    use = min(credit, subtotal)
    summary = ""
    if extra:
        summary += "\n".join(extra) + "\n\n"
    summary += f"Subtotal **{money(subtotal)}**"
    if use:
        summary += f"  ·  Credit −{money(use)}"
    notes = []
    if any(line.kind != IN_HAND for line in lines):
        notes.append(f"Win fees – you pay {config.RETAILER} retail yourself later.")
    if any(line.kind == IN_HAND for line in lines):
        notes.append("📦 In-hand items include shipping – you'll enter your address at checkout.")
    notes.append("Nothing is held until you check out.")
    summary += f"\n## Due at checkout: {money(subtotal - use)}\n-# " + " ".join(notes)
    children += [sep(), T(summary), row(btn("Check out", "checkout", G, "✅"), btn("Empty cart", "cartempty", D))]
    return screen(card(*children, color=TEAL), _nav(uid, "cart"))


def order_placed_view(uid: int, o: Order, jump_url: str):
    return screen(card(
        T(f"# ✅ Order placed\nYour order card `{o.code}` is ready in your private thread – pick how to pay there."),
        row(link("Go to my order", jump_url, "🧾")), color=GREEN), _nav(uid, None))


# ═════════════════════════ orders and help ═════════════════════════

def orders_view(uid: int):
    rows_ = repo.orders_for_user(uid, 12)
    if rows_:
        lines = []
        for o in rows_:
            label, emo, _ = STATUS.get(o.status, (o.status, "•", SLATE))
            where = f" · [open]({jump(o.channel_id, o.order_msg_id)})" if o.order_msg_id and o.channel_id else ""
            lines.append(f"{emo} `{o.code}` · {money(o.due_cents)} · {label} · {ts(o.created_at, 'd')}{where}")
        body = "\n".join(lines)
    else:
        body = "No orders yet. Your first one will show up here."
    credit = repo.get_credit(uid)
    if credit:
        body += f"\n\n💳 Store credit: **{money(credit)}** – used automatically at checkout."
    return screen(card(T("# 📦 Your orders"), T(body), color=TEAL), _nav(uid, "orders"))


def help_view(uid: int):
    title, body = texts.info_page("help", mention_for)
    return screen(card(T(f"# {title}"), T(body), color=TEAL), _nav(uid, "help"))


# ═════════════════════════ the order card ═════════════════════════

def progress(status: str, in_hand: bool = False) -> str | None:
    steps, step_done = (orders.SHIP_STEPS, orders.SHIP_STEP_DONE) if in_hand else (orders.STEPS, orders.STEP_DONE)
    done = step_done.get(status)
    if done is None:
        return None
    parts = []
    for i, name in enumerate(steps):
        dot = "🟢" if i < done else ("🟡" if i == done else "⚪")
        parts.append(f"{dot} {name}")
    return "  ─  ".join(parts)


def order_view(o: Order):
    """The buyer's order card. It updates itself through every step."""
    o = repo.get_order(o.code)
    c, s = o.code, o.status
    label, emo, color = STATUS.get(s, (s, "•", SLATE))
    kinds = repo.order_kinds(c)
    in_hand = kinds == {IN_HAND}
    has_wins = IN_HAND not in kinds or len(kinds) > 1
    prog = progress(s, in_hand)
    head = f"## 🧾 Order `{c}`\n" + (f"-# {prog}" if prog else f"**{emo} {label}**")
    money_line = (f"**{'Total' if IN_HAND in kinds else 'Win fee'} {money(o.due_cents)}**"
                  + (f" · credit used {money(o.credit_used)}" if o.credit_used else ""))
    children = [T(head), sep(), T(f"{items_text(repo.order_items(c))}\n{money_line}")]
    if o.ship_address:
        children.append(T(f"-# 📬 Ships to\n-# {address.lines(o.ship_address).replace(chr(10), chr(10) + '-# ')}"))
    if o.parent_code:
        children.append(T(f"-# 📦 Shipping part of order `{o.parent_code}` – paid together"))
    children.append(sep())
    rows_ = []
    methods = sellers.methods_for_order(o)  # the order's own seller: a later switch doesn't change it
    if s == "awaiting_payment" and not o.pay_method:
        later = f" You'll pay {config.RETAILER} retail later, after you get the login." if has_wins else ""
        children.append(T(f"### Step 2 · Pick how to pay\n⏳ Your items are held until {ts(o.hold_until, 't')} "
                          f"({ts(o.hold_until, 'R')}).{later}"))
        rows_.append(row(*[btn(name, f"paym:{c}:{key}", P) for key, (name, _) in methods.items()]))
        rows_.append(row(btn("Cancel order", f"ordcancel:{c}", D)))
    elif s == "awaiting_payment":
        name, handle = methods.get(o.pay_method, (sellers.method_name(o.pay_method), "ask staff"))
        children.append(T(f"### Step 2 · Send {'the payment' if IN_HAND in kinds else 'the win fee'}\n# {money(o.due_cents)}\nto **{name}**\n```\n{handle}\n```\n"
                          f"-# Put `{c}` in the note · ⏳ hold ends {ts(o.hold_until, 'R')}"))
        rows_.append(row(btn("I've sent the payment", f"sent:{c}", G, "✅"), btn("Change method", f"chg:{c}", S)))
        rows_.append(row(btn("Cancel order", f"ordcancel:{c}", D)))
    elif s == "payment_sent":
        children.append(T(f"### 🔎 Checking your payment\nStaff are matching your {sellers.method_name(o.pay_method)} "
                          f"payment from **{o.paid_from}**. Usually within the hour – you'll be pinged."))
    elif s == "paid" and in_hand:
        children.append(T("### ✅ Payment verified\nWe're packing your items – you'll get the tracking number here."))
    elif s == "paid":
        children.append(T("### ✅ Payment verified\nYour account login is on its way – you'll be pinged here."))
    elif s == "login_sent":
        dl = f" by **{ts(o.login_deadline)}** ({ts(o.login_deadline, 'R')})" if o.login_deadline else ""
        children.append(T(f"### 🔑 Your turn – check out on {config.RETAILER}{dl}\nUse your own card and address. "
                          f"Then remove them from the account and tap the button below."))
        rows_.append(row(btn(f"I placed my {config.RETAILER} order", f"placed:{c}", G, "📦"),
                         btn("Get sign-in code", f"code:{c}", P, "🔑") if mail_codes.watcher else None))
    elif s == "ordered":
        children.append(T(f"### 📦 Ordered\n{config.RETAILER} order **{o.target_order or '—'}**. "
                          f"We'll update this card when it ships. If {config.RETAILER} cancels, tell us here."))
    elif s == "shipped" and in_hand:
        trk = f"\nTracking: `{o.tracking}`" if o.tracking else ""
        children.append(T(f"### 🚚 Shipped\nYour items are on the way.{trk}"))
    elif s == "shipped":
        trk = f"\nTracking: `{o.tracking}`" if o.tracking else ""
        children.append(T(f"### 🚚 Shipped\n{config.RETAILER} order **{o.target_order or '—'}** is on its way.{trk}"))
    elif s == "complete":
        children.append(T(f"### 🎉 All done\nEnjoy your pull! A quick vouch in {mention_for('vouches')} helps a lot."))
    elif s == "target_cancelled":
        left = config.MAX_REPLACEMENTS - o.replacements
        children.append(T(f"### ⚠️ {config.RETAILER} cancelled this order\nPick a **new account** "
                          f"({left} replacement{'s' * (left != 1)} left) or a **refund** of {money(o.due_cents)}."))
        rows_.append(row(btn("New account", f"repl:{c}", P, "🔁"), btn("Refund", f"refund:{c}", S, "↩️")))
    elif s == "refund_requested":
        children.append(T(f"### ↩️ Refund requested\nStaff will send {money(o.due_cents)} back and confirm here."))
    elif s == "refunded":
        children.append(T(f"### ↩️ Refunded\nWe sent {money(o.due_cents)} back."))
    elif s == "credited":
        children.append(T(f"### 💳 Store credit issued\n{money(o.due_cents + o.credit_used)} credit – used "
                          f"automatically at your next checkout."))
    elif s == "expired":
        children.append(T("### ⌛ Hold ended\nThis order wasn't paid in time, so the items went back on sale."))
    elif s == "cancelled":
        children.append(T("### ✖️ Cancelled\nNothing was charged. The items went back on sale."))
    return screen(card(*children, *rows_, color=color))


# ═════════════════════════ the live stock card ═════════════════════════

def stock_view():
    prods = stock.live_products()
    total = sum(p.stock for p in prods)
    if prods:
        lines = [f"{'📦' if p.kind == IN_HAND else urgency(p.next_exp)} **{short(p.name)}** — {money(p.fee_cents)}\n"
                 f"-# `{bar(p.stock, p.total)}` {p.stock} left · {when_text(p.kind, p.next_exp)}"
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
