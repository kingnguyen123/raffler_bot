"""Target order confirmations found in the mail (Inbox or Spam) fill in the order number by themselves."""
import logging

import pytest

from helpers import BUYER, STAFF, T0, order_in, product
from raffler.buyer import logic as buyer_logic
from raffler.shared import confirmations, orders, threads
from raffler.shared.db import repo
from raffler.shared.mail_codes import Confirmation, Watcher, parse_confirmation
from test_mail_codes import FakeGmail, headers, make_watcher

SUBJECT = "Thanks for shopping with us! Here's your order #:{code}."


def confirmation(to="<54_rich_comical@icloud.com>", number="902003916437093", at=T0) -> bytes:
    return headers(to=f"Hide My Email {to}", code=number, at=at, subject=SUBJECT)


# ─────────── reading the email ───────────

def test_reads_your_example_email():
    (c,) = parse_confirmation(confirmation(), uid=9, folder="[Gmail]/Spam")
    assert c == Confirmation("54_rich_comical@icloud.com", "902003916437093", T0, 9, "[Gmail]/Spam")


def test_other_emails_are_not_confirmations():
    assert parse_confirmation(headers()) == []  # a sign-in code email
    assert parse_confirmation(headers(subject="Your order #{code} has shipped")) == []
    assert parse_confirmation(headers(subject="Thanks for shopping with us! See you soon.")) == []  # no number


async def test_watcher_reads_the_spam_folder_too(monkeypatch):
    gmail = FakeGmail({1: headers(code="111111")}, spam={1: confirmation(), 2: headers(to="<b@icloud.com>",
                                                                                         code="222222")})
    w = make_watcher(gmail, monkeypatch)
    await w.check_now()
    assert w.folders == ["INBOX", "[Gmail]/Spam"]
    assert w.get(["mastery.magma06@icloud.com"], T0 + 60).code == "111111"   # code in the Inbox
    assert w.get(["b@icloud.com"], T0 + 60).code == "222222"                 # code in Spam
    (c,) = w.take_confirmations()                                            # confirmation in Spam
    assert c.number == "902003916437093" and c.folder == "[Gmail]/Spam"
    assert w.take_confirmations() == []                                      # handed out once

    gmail.spam[3] = confirmation(number="111222333444")
    await w.check_now()
    await w.check_now()
    assert [c.number for c in w.take_confirmations()] == ["111222333444"]   # old mail isn't read again
    assert w.last_uid == {"INBOX": 1, "[Gmail]/Spam": 3}


async def test_without_a_spam_folder_it_still_reads_the_inbox(monkeypatch):
    gmail = FakeGmail({1: confirmation()})
    gmail.list = lambda: ("OK", [b'(\\HasNoChildren) "/" "INBOX"'])
    w = make_watcher(gmail, monkeypatch)
    await w.check_now()
    assert w.folders == ["INBOX"] and len(w.take_confirmations()) == 1


# ─────────── saving it on the order ───────────

class FakeWatcher:
    def __init__(self, found):
        self.found = list(found)

    def take_confirmations(self):
        found, self.found = self.found, []
        return found


async def login_sent(env, qty=1, name="Box A"):
    """A real order, checked out, paid and with the login sent. Returns (order code, its accounts, thread)."""
    pid = product(name, wins=5)
    repo.set_cart_qty(BUYER, pid, qty)
    thread = await threads.get_or_create_thread(env.buyer)
    o, _ = buyer_logic.checkout(BUYER, thread.id)
    orders.transition(o.code, "payment_sent", BUYER, paid_from="@alex")
    orders.transition(o.code, "verify", STAFF)
    orders.transition(o.code, "send_login", STAFF)
    return o.code, [w.email.lower() for w in repo.order_wins(o.code)], thread


def mail(email, number, at=T0 + 60, folder="INBOX"):
    return Confirmation(email, number, at, 1, folder)


async def test_confirmation_fills_in_the_order_number(discord_env, caplog):
    code, (acct,), thread = await login_sent(discord_env)
    caplog.set_level(logging.INFO)
    saved = await confirmations.handle_new(FakeWatcher([mail(acct, "902003916437093", folder="[Gmail]/Spam")]))
    assert saved == 1
    o = repo.get_order(code)
    assert o.status == "ordered" and o.target_order == "902003916437093"
    assert [w.target_order for w in repo.order_wins(code)] == ["902003916437093"]
    assert [w.status for w in repo.order_wins(code)] == ["used"]
    (event,) = [e for e in repo.events_for_order(code) if e.action == "placed"]
    assert event.actor_id is None and '"source": "email"' in event.data       # the bot did it
    assert "#902003916437093" in thread.sent[-1].content and "complete" in thread.sent[-1].content
    assert acct not in thread.sent[-1].content                                # account shown masked
    assert acct not in caplog.text and "folder=[Gmail]/Spam" in caplog.text


async def test_order_with_two_accounts_waits_for_both(discord_env):
    code, (a, b), thread = await login_sent(discord_env, qty=2)
    await confirmations.handle_new(FakeWatcher([mail(a, "111111111")]))
    o = repo.get_order(code)
    assert o.status == "ordered" and o.target_order == "111111111"
    assert "Still waiting on 1 more account." in thread.sent[-1].content

    await confirmations.handle_new(FakeWatcher([mail(b, "222222222", at=T0 + 120)]))
    o = repo.get_order(code)
    assert o.target_order == "111111111, 222222222"
    assert {w.email.lower(): w.target_order for w in repo.order_wins(code)} == {a: "111111111", b: "222222222"}
    assert "complete" in thread.sent[-1].content


async def test_same_email_twice_changes_nothing(discord_env):
    """After a restart the bot reads the last day of mail again: no second ping, no second event."""
    code, (acct,), thread = await login_sent(discord_env)
    await confirmations.handle_new(FakeWatcher([mail(acct, "902003916437093")]))
    pings, events = len(thread.sent), len(repo.events_for_order(code))
    assert await confirmations.handle_new(FakeWatcher([mail(acct, "902003916437093")])) == 0
    assert len(thread.sent) == pings and len(repo.events_for_order(code)) == events


async def test_an_older_order_on_the_same_account_is_ignored(discord_env):
    """The account was used before: an older confirmation must not be pinned on today's order."""
    code, (acct,), _ = await login_sent(discord_env)                    # login sent at T0
    assert await confirmations.handle_new(FakeWatcher([mail(acct, "999999999", at=T0 - 3600)])) == 0
    assert repo.get_order(code).status == "login_sent" and repo.get_order(code).target_order is None


async def test_unknown_account_or_finished_order_is_ignored(discord_env):
    code, (acct,), _ = await login_sent(discord_env)
    assert await confirmations.handle_new(FakeWatcher([mail("stranger@icloud.com", "123456789")])) == 0
    orders.transition(code, "complete", STAFF, number="555555555")
    assert await confirmations.handle_new(FakeWatcher([mail(acct, "123456789")])) == 0
    assert repo.get_order(code).target_order == "555555555"


async def test_imported_order_without_a_login_record_still_matches(discord_env):
    code = order_in("login_sent", product())
    acct = repo.order_wins(code)[0].email
    assert await confirmations.handle_new(FakeWatcher([mail(acct.lower(), "424242424")])) == 1
    assert repo.get_order(code).status == "ordered"


async def test_mark_complete_form_is_filled_in(discord_env):
    from raffler.staff import buttons as sb, modals as sm
    from test_flows import card_msg, click, press

    code, (acct,), _ = await login_sent(discord_env)
    await confirmations.handle_new(FakeWatcher([mail(acct, "902003916437093")]))
    o = repo.get_order(code)
    card = card_msg(discord_env.queue, o.queue_msg_id) if o.queue_msg_id else None
    inter = await press(sb.h_sdone, click(discord_env.staff, f"sdone:{code}", card))
    modal = inter.last()[1]["modal"]
    assert isinstance(modal, sm.CompleteModal) and modal.number.default == "902003916437093"


@pytest.mark.parametrize("statuses", [("login_sent",), ("ordered",)])
def test_mail_is_checked_while_orders_wait(conn, statuses):
    assert repo.count_status(*confirmations.WAITING) == 0
    order_in(statuses[0], product())
    assert repo.count_status(*confirmations.WAITING) == 1


def test_watcher_class_has_the_method_the_bot_calls():
    assert callable(Watcher("h", "u", "p").take_confirmations)
