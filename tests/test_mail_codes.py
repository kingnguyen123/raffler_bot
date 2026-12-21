"""Reading Target sign-in codes from the Gmail that Hide My Email forwards to."""
import asyncio
import email.utils

from raffler.shared import mail_codes
from raffler.shared.mail_codes import Code, Watcher, parse_headers

T0 = 1_800_000_000


def headers(to="Hide My Email <mastery.magma06@icloud.com>", code="123456", at=T0,
            subject="Enter code {code} to sign in to your Target.com account") -> bytes:
    """Headers shaped like a real forwarded code email (the code is made up)."""
    return (f"To: {to}\r\nSubject: {subject.format(code=code)}\r\n"
            f"Date: {email.utils.formatdate(at)}\r\n\r\n").encode()


def test_reads_the_account_and_code_from_the_headers():
    assert parse_headers(headers(), uid=7) == [Code("mastery.magma06@icloud.com", "123456", T0, 7)]


def test_ignores_other_emails():
    assert parse_headers(headers(subject="Your order {code} has shipped")) == []
    assert parse_headers(headers(subject="Enter code to sign in to your Target.com account")) == []  # no digits
    assert parse_headers(b"To: a@b.com\r\nSubject: hello\r\n\r\n") == []


def test_encoded_subject_and_capital_letters():
    subject = email.header.Header("Enter code 123456 to sign in to your Target.com account", "utf-8").encode()
    assert parse_headers(headers(to="<Mastery.Magma06@iCloud.com>", subject=subject))[0].email == \
        "mastery.magma06@icloud.com"


class FakeGmail:
    """Answers the IMAP calls the watcher makes, with an Inbox and a Spam folder, and counts the checks."""

    SPAM = "[Gmail]/Spam"

    def __init__(self, mails: dict[int, bytes], spam: dict[int, bytes] | None = None):
        self.boxes = {"INBOX": mails, self.SPAM: spam or {}}
        self.mails, self.spam = mails, self.boxes[self.SPAM]
        self.checks, self.selected = 0, None

    def noop(self):
        self.checks += 1

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
                      b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"']

    def select(self, box, readonly=False):
        assert readonly, "the bot must never change the mailbox"
        self.selected = box.strip('"')

    def uid(self, command, *args):
        mails = self.boxes[self.selected]
        if command == "SEARCH":
            query = args[1]
            first = int(query.split("UID ")[1].split(":")[0]) if "UID " in query else 0
            # like Gmail, "UID n:*" also returns the newest message even when it's older than n
            hits = [u for u in mails if u >= first] or ([max(mails)] if mails else [])
            return "OK", [" ".join(map(str, hits)).encode()]
        wanted = [int(u) for u in args[0].split(",")]
        return "OK", [(f"{u} (UID {u} BODY[HEADER] {{1}}".encode(), mails[u]) for u in wanted]


def make_watcher(gmail, monkeypatch):
    monkeypatch.setattr(mail_codes.util, "now", lambda: T0 + 60)
    w = Watcher("imap.example.com", "codes@example.com", "not-a-real-password")
    w.conn = gmail  # already "logged in"
    return w


async def test_watcher_keeps_the_newest_code_per_account(monkeypatch):
    gmail = FakeGmail({1: headers(code="111111", at=T0 - 30), 2: headers(to="<other@icloud.com>", code="222222")})
    w = make_watcher(gmail, monkeypatch)
    await w.check_now()
    assert w.get(["mastery.magma06@icloud.com"], T0 + 60).code == "111111"
    assert w.get(["nobody@icloud.com"], T0 + 60) is None

    gmail.mails[3] = headers(code="333333", at=T0)  # a newer code arrives
    await w.check_now()
    assert w.get(["MASTERY.magma06@icloud.com"], T0 + 60).code == "333333"
    assert w.last_uid["INBOX"] == 3
    await w.check_now()  # nothing new: the old messages aren't read again
    assert w.last_uid["INBOX"] == 3


async def test_old_codes_are_ignored(monkeypatch):
    w = make_watcher(FakeGmail({1: headers(at=T0 - 20 * 60)}), monkeypatch)
    await w.check_now()
    assert w.get(["mastery.magma06@icloud.com"], T0 + 60) is None


async def test_many_presses_at_once_share_one_gmail_check(monkeypatch):
    gmail = FakeGmail({1: headers()})
    w = make_watcher(gmail, monkeypatch)
    await asyncio.gather(*(w.check_now() for _ in range(20)))
    assert gmail.checks == 1


async def test_reconnects_when_gmail_drops_the_connection(monkeypatch):
    class Dropped:
        def noop(self):
            raise mail_codes.imaplib.IMAP4.abort("connection closed")

    gmail = FakeGmail({1: headers()})
    w = make_watcher(Dropped(), monkeypatch)
    monkeypatch.setattr(mail_codes.imaplib, "IMAP4_SSL", lambda host: gmail)
    gmail.login = lambda user, password: None
    await w.check_now()
    assert w.conn is gmail and w.get(["mastery.magma06@icloud.com"], T0 + 60).code == "123456"


async def test_newest_code_wins_when_the_buyer_asks_again(monkeypatch):
    # The buyer asked twice. The first (older) code was slow and reached Gmail AFTER the second one.
    gmail = FakeGmail({1: headers(code="222222", at=T0), 2: headers(code="111111", at=T0 - 40)})
    w = make_watcher(gmail, monkeypatch)
    await w.check_now()
    assert w.get(["mastery.magma06@icloud.com"], T0 + 60).code == "222222"

    gmail.mails[3] = headers(code="000000", at=T0 - 90)  # an even older one, arriving even later
    await w.check_now()
    assert w.get(["mastery.magma06@icloud.com"], T0 + 60).code == "222222"

    gmail.mails[4] = headers(code="333333", at=T0)  # same second as 222222, but reached Gmail later
    await w.check_now()
    assert w.get(["mastery.magma06@icloud.com"], T0 + 60).code == "333333"


async def test_newest_wins_inside_one_check_too(monkeypatch):
    gmail = FakeGmail({5: headers(code="555555", at=T0), 4: headers(code="444444", at=T0 - 30)})
    w = make_watcher(gmail, monkeypatch)
    await w.check_now()
    assert w.get(["mastery.magma06@icloud.com"], T0 + 60).code == "555555"
