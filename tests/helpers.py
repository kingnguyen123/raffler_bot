"""Small builders shared by the logic tests. Times come from the `clock` fixture (1_800_000_000)."""
from raffler.shared import db
from raffler.shared.db import repo
from raffler.shared.db.models import IN_HAND, IN_HAND_EXPIRES, RAFFLE

T0 = 1_800_000_000
BUYER = 42
STAFF = 7


def product(name="Box A", fee=1500, limit=3, wins=5, expires=T0 + 9000, emails=True, kind=RAFFLE) -> int:
    pid = repo.insert_product(name, fee, limit, T0, kind=kind)
    if kind == IN_HAND:  # units: no email, never expire
        for _ in range(wins):
            repo.insert_win(pid, None, IN_HAND_EXPIRES, "inhand", T0)
        return pid
    for i in range(wins):
        repo.insert_win(pid, f"{name.replace(' ', '')}{i}@x.com" if emails else None, expires + i, "csv", T0)
    return pid


def order_in(status: str, pid: int, qty: int = 1, code: str = "SH-TEST0001", credit_used: int = 0,
             fee: int = 1500, replacements: int = 0, user: int = BUYER) -> str:
    """An order already in `status`, with its wins in the matching state."""
    win_status = {"awaiting_payment": "reserved", "payment_sent": "reserved", "paid": "sold", "login_sent": "sold",
                  "ordered": "used", "shipped": "used", "complete": "used", "target_cancelled": "cancelled",
                  "refund_requested": "cancelled", "refunded": "cancelled", "credited": "cancelled"}.get(status)
    total = qty * fee
    with db.transaction():
        repo.insert_order(code, user, 1, status, total, credit_used, total - credit_used, T0, T0 + 7200)
        repo.insert_order_item(code, pid, repo.get_product(pid).name, fee, qty, repo.get_product(pid).kind)
        if win_status:
            repo.allocate(code, pid, qty, win_status, T0)
        repo.update_order(code, replacements=replacements, pay_method="venmo")
    return code


def snapshot(code: str):
    """Everything a refused move must leave alone."""
    return (repo.get_order(code), repo.order_wins(code), repo.get_credit(BUYER),
            len(repo.events_for_order(code)), db.conn.execute("SELECT COUNT(*) FROM wins WHERE status='available'")
            .fetchone()[0])


def win_statuses(code: str) -> list[str]:
    return sorted(w.status for w in repo.order_wins(code))
