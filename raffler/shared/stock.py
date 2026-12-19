"""Stock rules and the "stock card needs a redraw" flags. No Discord import.

Nothing redraws the stock card directly. Code that changes stock calls
mark_dirty(); a loop in bot.py redraws at most every 10 seconds.
"""
from raffler.shared import util
from raffler.shared.db import repo
from raffler.shared.db.models import LiveProduct


def live_products(query: str | None = None) -> list[LiveProduct]:
    return repo.live_products(util.now(), query)


def get_live(product_id: int) -> LiveProduct | None:
    return repo.get_live(product_id, util.now())


def check_limit(user_id: int, p: LiveProduct, new_cart_qty: int) -> str | None:
    """Return a problem string, or None if this cart quantity is allowed."""
    if new_cart_qty > p.stock:
        return f"Only {p.stock} left of **{util.short(p.name)}**."
    held = repo.user_holding(user_id, p.id)
    if held + new_cart_qty > p.per_person_limit:
        left = max(0, p.per_person_limit - held)
        return f"Limit is {p.per_person_limit} per person for **{util.short(p.name)}** – you can add {left} more."
    return None


def hot_products(limit: int = 3) -> tuple[list[LiveProduct], dict[int, int]]:
    """Most sold in the last 24 hours, then soonest expiry. Returns (products, {product_id: sold})."""
    sold = repo.sold_last_day(util.now())
    live = live_products()
    live.sort(key=lambda p: (-sold.get(p.id, 0), p.next_exp))
    return live[:limit], sold


# ═════════════════════════ dirty flags ═════════════════════════

_dirty = {"stock": False, "queue_summary": False}


def mark_dirty(what: str = "stock") -> None:
    _dirty[what] = True


def take_dirty(what: str = "stock") -> bool:
    """True if a redraw is needed; clears the flag."""
    was = _dirty[what]
    _dirty[what] = False
    return was
