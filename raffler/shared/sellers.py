"""Who buyers pay. Each seller has their own handles; one seller is "current" and new orders pay them.
An order keeps its seller, so switching never changes the handles a buyer was already shown.
"""
from raffler import config
from raffler.shared.db import repo
from raffler.shared.db.models import Order, Seller

# key: display name. Keys match the order's pay_method and the paym:<code>:<key> buttons.
METHODS = {"paypal": "PayPal", "venmo": "Venmo", "zelle": "Zelle", "cashapp": "Cash App"}


def handles(seller: Seller | None) -> dict[str, tuple[str, str]]:
    """{method: (display name, handle)} for the methods this seller has, like config.PAYMENT_METHODS."""
    if seller is None:
        return dict(config.PAYMENT_METHODS)
    return {k: (name, h) for k, name in METHODS.items() if (h := (getattr(seller, k) or "").strip())}


def current() -> Seller | None:
    sid = repo.get_setting("seller:current")
    return repo.get_seller(int(sid)) if sid else None


def since() -> int:
    return int(repo.get_setting("seller:since", "0") or 0)


def for_order(o: Order) -> Seller | None:
    return repo.get_seller(o.seller_id) if o.seller_id else current()


def methods_for_order(o: Order) -> dict[str, tuple[str, str]]:
    return handles(for_order(o))


def method_name(key: str | None) -> str:
    return METHODS.get(key or "", key or "payment")
