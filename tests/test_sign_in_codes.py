"""The Get sign-in code button (Step 20): only your own accounts, only while checking out."""
import asyncio
import logging

import pytest

import fake_discord as fd
from helpers import BUYER, STAFF, T0, order_in, product
from raffler.buyer import buttons as bb, logic, views as bv
from raffler.shared import mail_codes
from raffler.shared.db import repo
from raffler.shared.mail_codes import Code
from raffler.shared.orders import NotAllowed
from raffler.staff import views as sv
from test_flows import click, press


class FakeWatcher:
    def __init__(self, codes=(), fail=False, on_check=None):
        self.codes = {c.email.lower(): c for c in codes}  # like the real one
        self.fail, self.checks, self.on_check = fail, 0, on_check

    async def check_now(self):
        self.checks += 1
        if self.on_check:
            self.on_check(self)
        if self.fail:
            raise OSError("gmail is down")

    def get(self, emails, now):
        return mail_codes.Watcher.get(self, emails, now)


@pytest.fixture(autouse=True)
async def fresh_limits(monkeypatch):
    monkeypatch.setattr(logic, "_code_last", {})
    monkeypatch.setattr(logic, "_code_count", {})
    monkeypatch.setattr(mail_codes, "watcher", None)
    monkeypatch.setattr(bb, "CODE_POLL_SECONDS", 0)  # don't really wait in tests
    monkeypatch.setattr(bb, "_code_waiters", {})
    yield
    for task in list(bb._code_waiters.values()):
        task.cancel()


async def finish_waiting(code):
    task = bb._code_waiters.get(code)
    if task is not None:
        await task


def login_order(**kw):
    code = order_in("login_sent", product(), **kw)
    repo.update_order(code, login_deadline=T0 + 3600)
    return code


async def test_shows_the_code_only_to_the_buyer(discord_env, monkeypatch, caplog):
    code = login_order()
    email = repo.order_wins(code)[0].email
    monkeypatch.setattr(mail_codes, "watcher", FakeWatcher([Code(email, "123456", T0 - 60)]))
    caplog.set_level(logging.DEBUG)
    inter = await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    kind, kw = inter.last()
    assert kind == "followup" and kw["ephemeral"] and "123456" in kw["content"]
    assert "BoxA0***@x.com" in kw["content"] and email not in kw["content"]  # masked
    assert "123456" not in caplog.text  # never logged
    (event,) = [e for e in repo.events_for_order(code) if e.action == "code_fetched"]
    assert '"found": true' in event.data and "123456" not in event.data


async def test_no_code_yet_then_it_arrives(discord_env, monkeypatch, clock):
    code = login_order()
    email = repo.order_wins(code)[0].email

    def arrive_on_third_check(w):
        clock["now"] += 5
        if w.checks == 3:
            w.codes[email.lower()] = Code(email, "654321", clock["now"])

    monkeypatch.setattr(mail_codes, "watcher", FakeWatcher(on_check=arrive_on_third_check))
    inter = await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    assert "No code yet" in inter.texts() and "keep checking for 3 minutes" in inter.texts()
    await finish_waiting(code)
    kind, kw = inter.last()
    assert kind == "followup_edit" and "654321" in kw["content"]  # the same message now shows the code
    assert code not in bb._code_waiters


async def test_no_code_after_3_minutes_says_resend(discord_env, monkeypatch, clock):
    code = login_order()

    def a_minute_passes(w):
        clock["now"] += 60

    monkeypatch.setattr(mail_codes, "watcher", FakeWatcher(on_check=a_minute_passes))
    inter = await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    await finish_waiting(code)
    kind, kw = inter.last()
    assert kind == "followup_edit" and "No code after 3 minutes" in kw["content"] and "Resend code" in kw["content"]


async def test_a_new_press_takes_over_the_wait(discord_env, monkeypatch, clock):
    code = login_order()
    monkeypatch.setattr(mail_codes, "watcher", FakeWatcher())
    monkeypatch.setattr(bb, "CODE_POLL_SECONDS", 3600)  # the first wait just sleeps
    await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    first = bb._code_waiters[code]
    clock["now"] += 30
    await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    await asyncio.sleep(0)
    assert first.cancelled() and bb._code_waiters[code] is not first


async def test_old_codes_and_other_accounts_are_not_shown(discord_env, monkeypatch):
    code = login_order()
    email = repo.order_wins(code)[0].email
    monkeypatch.setattr(mail_codes, "watcher", FakeWatcher([Code(email, "111111", T0 - 20 * 60),
                                                            Code("someone@else.com", "222222", T0)]))
    inter = await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    assert "No code yet" in inter.texts() and "111111" not in inter.texts() and "222222" not in inter.texts()


async def test_gmail_down(discord_env, monkeypatch):
    code = login_order()
    monkeypatch.setattr(mail_codes, "watcher", FakeWatcher(fail=True))
    inter = await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    assert "Couldn't reach the code inbox" in inter.texts()


async def test_off_when_mail_isnt_set_up(discord_env):
    code = login_order()
    inter = await press(bb.h_code, click(discord_env.buyer, f"code:{code}"))
    assert "aren't set up" in inter.texts()
    o = repo.get_order(code)
    assert "code:" not in " ".join(fd.custom_ids(bv.order_view(o)) + fd.custom_ids(sv.login_view(o, "x", T0)))


async def test_button_on_login_card_and_order_card(discord_env, monkeypatch):
    monkeypatch.setattr(mail_codes, "watcher", FakeWatcher())
    code = login_order()
    o = repo.get_order(code)
    assert f"code:{code}" in fd.custom_ids(bv.order_view(o))
    assert f"code:{code}" in fd.custom_ids(sv.login_view(o, "Account 1: a@x.com", T0 + 3600))


def test_only_your_own_order_while_checking_out(conn, clock):
    code = login_order()
    with pytest.raises(NotAllowed, match="not your order"):
        logic.code_request(BUYER + 1, code, False, T0)
    assert logic.code_request(STAFF, code, True, T0)[1]  # staff may help
    paid = order_in("paid", product("Box B"), code="SH-PAID")
    with pytest.raises(NotAllowed, match="only available while"):
        logic.code_request(BUYER, paid, False, T0)
    late = login_order(code="SH-LATE")
    with pytest.raises(NotAllowed, match="login window"):
        logic.code_request(BUYER, late, False, T0 + 3600)


def test_rate_limits(conn, clock):
    code = login_order()
    logic.code_request(BUYER, code, False, T0)
    with pytest.raises(NotAllowed, match="wait 15 seconds"):
        logic.code_request(BUYER, code, False, T0 + 5)
    for i in range(1, logic.CODE_MAX_PER_ORDER):
        logic.code_request(BUYER, code, False, T0 + 20 * i)
    with pytest.raises(NotAllowed, match="most code checks"):
        logic.code_request(BUYER, code, False, T0 + 20 * 100)
