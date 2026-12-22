"""Each seller has their own Gmail. The bot reads all of them as if they were one inbox."""
import pytest

from raffler import config
from raffler.shared import mail_codes
from raffler.shared.mail_codes import Mailboxes
from test_confirmations import confirmation
from test_mail_codes import T0, FakeGmail, headers, make_watcher

ENV = {"SELLER_1_NAME": "Kiet", "SELLER_2_NAME": "King",
       "SELLER_1_MAIL_USER": " kiet.codes@gmail.com ", "SELLER_1_MAIL_APP_PASSWORD": "abcd efgh ijkl mnop",
       "SELLER_2_MAIL_USER": "king.codes@gmail.com", "SELLER_2_MAIL_APP_PASSWORD": "qrst uvwx yzab cdef"}


def test_each_gmail_belongs_to_its_seller():
    assert config._mailboxes(ENV) == [("Kiet", "imap.gmail.com", "kiet.codes@gmail.com", "abcdefghijklmnop"),
                                      ("King", "imap.gmail.com", "king.codes@gmail.com", "qrstuvwxyzabcdef")]


def test_a_gmail_without_its_password_is_skipped():
    env = dict(ENV, SELLER_2_MAIL_APP_PASSWORD="")
    assert [m[0] for m in config._mailboxes(env)] == ["Kiet"]
    assert config._mailboxes({}) == [] and mail_codes.make([]) is None


def test_the_old_single_inbox_still_works():
    env = {"MAIL_USER": "codes@gmail.com", "MAIL_APP_PASSWORD": "abcd efgh ijkl mnop"}
    assert config._mailboxes(env) == [("", "imap.gmail.com", "codes@gmail.com", "abcdefghijklmnop")]
    both = dict(ENV, MAIL_USER="king.codes@gmail.com", MAIL_APP_PASSWORD="x")  # same Gmail: not read twice
    assert len(config._mailboxes(both)) == 2


def two_inboxes(monkeypatch, kiet_mail, king_mail):
    kiet, king = make_watcher(FakeGmail(kiet_mail), monkeypatch), make_watcher(FakeGmail(king_mail), monkeypatch)
    kiet.seller, king.seller = "Kiet", "King"
    return Mailboxes([kiet, king]), kiet, king


async def test_codes_are_found_in_either_gmail(monkeypatch):
    boxes, kiet, king = two_inboxes(monkeypatch, {1: headers(to="<a@icloud.com>", code="111111")},
                                    {1: headers(to="<b@icloud.com>", code="222222")})
    await boxes.check_now()
    assert boxes.get(["a@icloud.com"], T0 + 60).code == "111111"   # in Kiet's Gmail
    assert boxes.get(["b@icloud.com"], T0 + 60).code == "222222"   # in King's Gmail
    assert boxes.get(["nobody@icloud.com"], T0 + 60) is None
    assert boxes.for_seller("king") is king and boxes.for_seller("Nobody") is None


async def test_newest_code_wins_across_both(monkeypatch):
    boxes, _, _ = two_inboxes(monkeypatch, {1: headers(code="111111", at=T0 - 30)}, {1: headers(code="222222", at=T0)})
    await boxes.check_now()
    assert boxes.get(["mastery.magma06@icloud.com"], T0 + 60).code == "222222"


async def test_confirmations_from_both_gmails(monkeypatch):
    boxes, _, _ = two_inboxes(monkeypatch, {1: confirmation(number="111111111")},
                              {1: confirmation(number="222222222")})
    await boxes.check_now()
    assert sorted(c.number for c in boxes.take_confirmations()) == ["111111111", "222222222"]
    assert boxes.take_confirmations() == []


async def test_one_gmail_down_the_other_still_works(monkeypatch, caplog):
    class Down:
        def noop(self):
            raise OSError("gmail is down")

        def login(self, user, password):
            raise OSError("gmail is down")

    boxes, kiet, king = two_inboxes(monkeypatch, {}, {1: headers(code="222222")})
    kiet.conn = Down()
    monkeypatch.setattr(mail_codes.imaplib, "IMAP4_SSL", lambda host: Down())
    for _ in range(3):
        await boxes.check_now()                                     # no error: King's Gmail worked
    assert boxes.get(["mastery.magma06@icloud.com"], T0 + 60).code == "222222"
    assert caplog.text.count("mail check failed seller=Kiet") == 1  # logged once, not every 5 s

    king.conn = Down()
    with pytest.raises(OSError):                                    # both down: the bot hears about it
        await boxes.check_now()
