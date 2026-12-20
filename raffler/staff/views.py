"""Staff screens: the queue card, the login card and the info posts. Read-only."""
from raffler import config
from raffler.shared import address, mail_codes, orders, sellers, texts, util
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND, OPEN_STATUSES, Order
from raffler.shared.ui import (D, G, GREEN, ORANGE, P, S, SLATE, STATUS, TEAL, T, btn, card, items_text, jump, link,
                               mention_for, payment_name, row, screen, sep, ts)
from raffler.shared.util import money


def staff_view(o: Order):
    """The order's card in #order-queue."""
    o = repo.get_order(o.code)
    c, s = o.code, o.status
    label, emo, color = STATUS.get(s, (s, "•", SLATE))
    in_hand = repo.order_kinds(c) == {IN_HAND}
    accts = [w for w in repo.order_wins(c) if w.source != "inhand"]
    acct_lines = "\n".join(f"`{w.email or 'no email'}` · {w.status} · exp {ts(w.expires_at, 'R')}"
                           for w in accts[:10]) or "—"
    info = (f"Buyer <@{o.user_id}> · {money(o.due_cents)}"
            + (f" (+{money(o.credit_used)} credit)" if o.credit_used else "")
            + (f"\nPays to **{seller.name}**" if (seller := repo.get_seller(o.seller_id)) else "")
            + (f"\nPaid with **{payment_name(o.pay_method)}** from **{o.paid_from}**" if o.paid_from else "")
            + ("" if in_hand else f"\nReplacements {o.replacements}/{config.MAX_REPLACEMENTS}")
            + (f" · {config.RETAILER} order **{o.target_order}**" if o.target_order else "")
            + (f"\n📦 Shipping part of `{o.parent_code}` (paid together)" if o.parent_code else ""))
    children = [T(f"## {emo} `{c}` · {label}\n-# placed {ts(o.created_at)}"), sep(),
                T(f"{items_text(repo.order_items(c))}\n{info}")]
    if accts or not o.ship_address:
        children.append(T(f"**Accounts**\n{acct_lines}"))
    if o.ship_address:
        shipped = (f"\nShipped {ts(o.shipped_at, 'd')} · tracking `{o.tracking or '—'}`" if o.shipped_at
                   else "\n-# Not shipped yet")
        children.append(T(f"**📬 Ship to**\n```\n{address.lines(o.ship_address)}\n```{shipped}"))
    acts = []
    if s == "payment_sent":
        acts = [btn("Verify payment", f"sverify:{c}", G, "✅"), btn("Not found", f"sreject:{c}", D)]
    elif s == "paid" and in_hand:
        acts = [btn("Mark shipped", f"sship:{c}", P, "📦")]
    elif s == "paid":
        acts = [btn("Send login", f"slogin:{c}", P, "🔑")]
    elif s == "shipped" and in_hand:
        acts = [btn("Mark complete", f"sdone:{c}", G)]
    elif s in ("login_sent", "ordered", "shipped"):
        acts = [btn("Mark complete", f"sdone:{c}", G), btn(f"{config.RETAILER} cancelled", f"stcancel:{c}", D),
                btn("Buyer's fault → credit", f"sbuyerfail:{c}", S)]
    elif s == "refund_requested":
        acts = [btn("Mark refunded", f"srefunded:{c}", G, "↩️")]
    if s in ("awaiting_payment", "payment_sent"):
        acts.append(btn("Cancel order", f"scancel:{c}", S))
    goto = link("Order thread", jump(o.channel_id, o.order_msg_id), "↗️") if o.channel_id else None
    children.append(row(*acts, goto) if (acts or goto) else None)
    return screen(card(*children, color=color))


def buyer_post_view(user_id: int, title: str):
    """The first message of a buyer's post in #order-queue. Their order cards follow it."""
    return screen(card(
        T(f"## 👤 {title.split(' · ')[0]}\n<@{user_id}> · user id `{user_id}`"),
        T("-# Every order from this buyer gets a staff card below. The post's tags show what their open orders "
          "wait on."), color=SLATE))


def queue_rows() -> list[tuple[Order, int, str]]:
    """Open orders with a queue post, oldest wait first: [(order, since, tag key)]."""
    return [(o, since, orders.queue_tag(o.status, orders.is_in_hand(o.code)))
            for o, since in repo.queue_orders(OPEN_STATUSES) if o.queue_thread_id or o.queue_msg_id]


def queue_summary_view():
    """The pinned "Queue summary" post: how many orders wait under each tag, and the longest wait."""
    rows = queue_rows()
    lines = []
    for key, name, emoji in orders.QUEUE_TAGS:
        if key == "done":
            continue
        waits = [since for _, since, k in rows if k == key]
        oldest = f" · oldest {ts(min(waits), 'R')}" if waits else ""
        lines.append(f"{emoji} **{name}** · {len(waits)}{oldest}")
    staff_waiting = sum(1 for o, _, _ in rows if o.status in orders.STAFF_ACTION_STATUSES)
    return screen(card(
        T(f"## 📊 Queue summary\n-# Updated {ts(util.now(), 'R')} · filter the posts by tag to see each step"),
        sep(), T("\n".join(lines)), sep(),
        T(f"**{staff_waiting}** order{'s' * (staff_waiting != 1)} waiting on staff."),
        row(btn("Next order", "snext", G, "⏭️", disabled=staff_waiting == 0)), color=ORANGE),
        payment_card())


def payment_card():
    """Who new orders pay, with a button to switch to each other seller."""
    now_paying = sellers.current()
    if now_paying is None:
        return None
    n, cents = repo.sales_since(now_paying.id, sellers.since())
    handles = " · ".join(f"{name} `{h}`" for name, h in sellers.handles(now_paying).values())
    others = [s for s in repo.sellers() if s.id != now_paying.id]
    return card(
        T(f"### 💳 Payments go to: {now_paying.name}\n{handles}\n"
          f"-# Since {ts(sellers.since(), 'f')} · {n} order{'s' * (n != 1)} · {util.money(cents)} · "
          f"orders already placed keep their seller"),
        row(*[btn(f"Switch to {s.name}", f"spayswitch:{s.id}", S, "🔁") for s in others[:5]]) if others else None,
        color=TEAL)


def sellers_text() -> str:
    """/payment list"""
    cur = sellers.current()
    out = []
    for s in repo.sellers(active_only=False):
        handles = " · ".join(f"{name} `{h}`" for name, h in sellers.handles(s).values()) or "no handles"
        mark = " · ✅ **getting paid now**" if cur and s.id == cur.id else ""
        out.append(f"**{s.name}**{mark}\n{handles}")
    return "\n\n".join(out) or "No sellers."


def queue_list_text() -> str:
    """/queue: every open order, oldest wait first, with a link to its post."""
    names = {key: (name, emoji) for key, name, emoji in orders.QUEUE_TAGS}
    out = []
    for o, since, key in queue_rows():
        name, emoji = names[key]
        where = jump(o.queue_thread_id, o.queue_msg_id) if o.queue_thread_id else jump(o.channel_id, o.order_msg_id)
        out.append(f"{emoji} `{o.code}` · {name} · since {ts(since, 'R')} · [open]({where})")
    return ("\n".join(out) or "No open orders. 🎉")[:1990]


def login_view(o: Order, details: str, deadline: int):
    return screen(card(
        T(f"<@{o.user_id}>\n## 🔑 Your login · `{o.code}`"),
        T(f"```\n{details}\n```"),
        T(f"Check out on {config.RETAILER} by **{ts(deadline)}** ({ts(deadline, 'R')}).\n"
          f"• Use **your own** shipping address and card – apartment/unit on Address Line 1.\n"
          f"• When it goes through, remove your card and address from the account.\n"
          f"• Then tap **I placed my {config.RETAILER} order** on your order card."
          + (f"\n• {config.RETAILER} asks for a code? Tap **Get sign-in code**." if mail_codes.watcher else "")),
        row(btn("Get sign-in code", f"code:{o.code}", P, "🔑")) if mail_codes.watcher else None,
        color=GREEN))


def info_view(key: str, button=None):
    title, body = texts.info_page(key, mention_for)
    return screen(card(T(f"# {title}"), sep(), T(body), sep(line=False), T(f"-# {config.FOOTER}"),
                       row(button) if button else None, color=ORANGE if key != "storefront" else TEAL))


def events_text(code: str) -> str:
    """/debug order: the order's history, oldest first."""
    events = repo.events_for_order(code)
    if not events:
        return f"No history for `{code}`."
    lines = [f"**History of `{code}`**"]
    for e in events:
        who = f"<@{e.actor_id}>" if e.actor_id else "bot"
        move = f" {e.from_status or '—'} → {e.to_status}" if e.to_status and e.to_status != e.from_status else ""
        lines.append(f"{ts(e.at, 'f')} · **{e.action}**{move} · {who}" + (f" · `{e.data}`" if e.data else ""))
    return "\n".join(lines)[:1990]
