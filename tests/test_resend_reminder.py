"""3 minutes after the login is sent with no sign-in code in the mail: remind the buyer to click Resend code."""
from helpers import T0
from raffler.buyer import buttons as bb
from raffler.shared import mail_codes
from raffler.shared.db import repo
from raffler.shared.mail_codes import Code
from test_confirmations import login_sent


class FakeWatcher:
    def __init__(self, codes=()):
        self.codes = {c.email.lower(): c for c in codes}

    def get(self, emails, now):
        return mail_codes.Watcher.get(self, emails, now)


def reminders(thread):
    return [m.content for m in thread.sent if m.content and "Resend code" in m.content]


async def test_no_code_after_3_minutes_reminds_the_buyer_once(discord_env, clock):
    code, (acct,), thread = await login_sent(discord_env)       # login sent at T0
    w = FakeWatcher()
    clock["now"] = T0 + 2 * 60 + 59
    assert await bb.remind_resend(w, clock["now"]) == 0         # not 3 minutes yet
    clock["now"] = T0 + 3 * 60
    assert await bb.remind_resend(w, clock["now"]) == 1
    (text,) = reminders(thread)
    assert text.startswith(f"🔔 <@{discord_env.buyer.id}> **{code}**")
    assert "sign-in page, click **Resend code**" in text and "Get sign-in code" in text
    assert acct not in text.lower() and "***@x.com" in text     # account masked
    clock["now"] += 60
    assert await bb.remind_resend(w, clock["now"]) == 0         # only once
    assert len(reminders(thread)) == 1


async def test_no_reminder_when_the_code_came_in(discord_env, clock):
    code, (acct,), thread = await login_sent(discord_env)
    clock["now"] = T0 + 3 * 60
    w = FakeWatcher([Code(acct, "123456", T0 + 90)])            # arrived 90 s after the login
    assert await bb.remind_resend(w, clock["now"]) == 0
    assert reminders(thread) == []


async def test_a_code_from_before_the_login_does_not_count(discord_env, clock):
    code, (acct,), thread = await login_sent(discord_env)
    clock["now"] = T0 + 3 * 60
    w = FakeWatcher([Code(acct, "123456", T0 - 10 * 60)])       # an old code for the same account
    assert await bb.remind_resend(w, clock["now"]) == 1


async def test_two_accounts_any_code_is_enough(discord_env, clock):
    code, (a, b), thread = await login_sent(discord_env, qty=2)
    clock["now"] = T0 + 3 * 60
    assert await bb.remind_resend(FakeWatcher([Code(b, "123456", T0 + 30)]), clock["now"]) == 0


async def test_no_late_reminder_after_the_bot_was_off(discord_env, clock):
    code, _, thread = await login_sent(discord_env)
    clock["now"] = T0 + 60 * 60                                 # the bot comes back an hour later
    assert await bb.remind_resend(FakeWatcher(), clock["now"]) == 0
    assert reminders(thread) == []


async def test_only_orders_waiting_on_the_login(discord_env, clock):
    from helpers import STAFF
    from raffler.shared import orders

    code, _, thread = await login_sent(discord_env)
    orders.transition(code, "placed", STAFF, number="902003916437093")   # already ordered
    clock["now"] = T0 + 3 * 60
    assert await bb.remind_resend(FakeWatcher(), clock["now"]) == 0
    assert repo.get_order(code).status == "ordered"
