"""Staff screens: the queue card, the login card and the info posts. Read-only."""
from raffler import config
from raffler.shared import texts
from raffler.shared.db import repo
from raffler.shared.db.models import Order
from raffler.shared.ui import (D, G, GREEN, ORANGE, P, S, SLATE, STATUS, TEAL, T, btn, card, items_text, jump, link,
                               mention_for, payment_name, row, screen, sep, ts)
from raffler.shared.util import money


def staff_view(o: Order):
    """The order's card in #order-queue."""
    o = repo.get_order(o.code)
    c, s = o.code, o.status
    label, emo, color = STATUS.get(s, (s, "•", SLATE))
    accts = repo.order_wins(c)
    acct_lines = "\n".join(f"`{w.email or 'no email'}` · {w.status} · exp {ts(w.expires_at, 'R')}"
                           for w in accts[:10]) or "—"
    info = (f"Buyer <@{o.user_id}> · {money(o.due_cents)}"
            + (f" (+{money(o.credit_used)} credit)" if o.credit_used else "")
            + (f"\nPaid with **{payment_name(o.pay_method)}** from **{o.paid_from}**" if o.paid_from else "")
            + f"\nReplacements {o.replacements}/{config.MAX_REPLACEMENTS}"
            + (f" · {config.RETAILER} order **{o.target_order}**" if o.target_order else ""))
    children = [T(f"## {emo} `{c}` · {label}\n-# placed {ts(o.created_at)}"), sep(),
                T(f"{items_text(repo.order_items(c))}\n{info}"), T(f"**Accounts**\n{acct_lines}")]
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
    goto = link("Order thread", jump(o.channel_id, o.order_msg_id), "↗️") if o.channel_id else None
    children.append(row(*acts, goto) if (acts or goto) else None)
    return screen(card(*children, color=color))


def login_view(o: Order, details: str, deadline: int):
    return screen(card(
        T(f"<@{o.user_id}>\n## 🔑 Your login · `{o.code}`"),
        T(f"```\n{details}\n```"),
        T(f"Check out on {config.RETAILER} by **{ts(deadline)}** ({ts(deadline, 'R')}).\n"
          f"• Use **your own** shipping address and card – apartment/unit on Address Line 1.\n"
          f"• When it goes through, remove your card and address from the account.\n"
          f"• Then tap **I placed my {config.RETAILER} order** on your order card."),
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
