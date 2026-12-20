"""What the repo returns: frozen dataclasses with the same fields as the tables.

Using these instead of sqlite3.Row means a typo like order.stauts fails loudly
instead of quietly returning nothing. from_row() reads only the fields listed
here, so adding a column in a later migration doesn't break anything.
"""
import dataclasses
import sqlite3
from dataclasses import dataclass
from typing import Self

RAFFLE = "raffle"          # a raffle win: the buyer gets a login and checks out on the retailer
IN_HAND = "inhand"         # an item on hand: staff ship it to the buyer's address
IN_HAND_EXPIRES = 4102444800  # 2100-01-01: in-hand units never expire

# Orders in these statuses count towards the per-person limit (old common.ACTIVE_STATUSES).
ACTIVE_STATUSES = ("awaiting_payment", "payment_sent", "paid", "login_sent", "ordered", "shipped",
                   "target_cancelled", "refund_requested", "complete", "credited")
# Orders in these statuses are still in progress (the "open orders" count on the home screen).
OPEN_STATUSES = ("awaiting_payment", "payment_sent", "paid", "login_sent", "ordered", "shipped",
                 "target_cancelled", "refund_requested")


class _Model:
    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{f.name: row[f.name] for f in dataclasses.fields(cls)})

    @classmethod
    def field_names(cls) -> set[str]:
        return {f.name for f in dataclasses.fields(cls)}


@dataclass(frozen=True)
class Product(_Model):
    id: int
    name: str
    fee_cents: int          # -1 = no fee yet, hidden from the store
    qty: int                # unused since version 1; stock is the wins table
    per_person_limit: int
    expires_at: int
    image_url: str | None
    active: int
    announced: int
    created_at: int
    kind: str               # RAFFLE or IN_HAND


@dataclass(frozen=True)
class LiveProduct(Product):
    """A product on sale right now, with its stock."""
    stock: int              # available, unexpired wins
    next_exp: int           # soonest expiry among them
    total: int              # all unexpired wins, any status (for the stock bar)


@dataclass(frozen=True)
class ProductSummary(Product):
    """One line of /product list."""
    avail: int              # available, unexpired wins
    pending: int            # reserved or sold wins
    nx: int | None          # soonest expiry among available wins


@dataclass(frozen=True)
class Win(_Model):
    id: int
    product_id: int
    email: str | None
    expires_at: int
    status: str             # available, reserved, sold, used, cancelled
    order_code: str | None
    target_order: str | None
    source: str | None      # csv or manual
    created_at: int


@dataclass(frozen=True)
class Order(_Model):
    code: str
    user_id: int
    channel_id: int | None
    status: str
    total_cents: int
    credit_used: int
    due_cents: int
    created_at: int
    hold_until: int
    pay_method: str | None
    paid_from: str | None
    staff_msg_id: int | None
    replacements: int
    target_order: str | None
    login_deadline: int | None
    order_msg_id: int | None
    queue_msg_id: int | None
    tracking: str | None
    ship_address: str | None    # JSON (see shared/address.py), orders with in-hand items
    shipped_at: int | None
    parent_code: str | None     # the mixed order this shipping order was split from
    queue_thread_id: int | None # its post in the #order-queue forum (queue_msg_id is the post's first message)
    seller_id: int | None       # who the buyer pays (saved at checkout; a later switch doesn't change it)


@dataclass(frozen=True)
class Seller(_Model):
    id: int
    name: str
    paypal: str | None
    venmo: str | None
    zelle: str | None
    cashapp: str | None
    active: int
    created_at: int


@dataclass(frozen=True)
class OrderItem(_Model):
    id: int
    order_code: str
    product_id: int
    product_name: str
    fee_cents: int
    qty: int
    kind: str


@dataclass(frozen=True)
class CartLine(_Model):
    product_id: int
    qty: int
    name: str
    fee_cents: int
    kind: str


@dataclass(frozen=True)
class Event(_Model):
    id: int
    at: int
    actor_id: int | None
    order_code: str | None
    action: str
    from_status: str | None
    to_status: str | None
    data: str | None        # JSON
