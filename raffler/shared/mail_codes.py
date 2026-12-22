"""Target sign-in codes, read from the Gmail inbox that Hide My Email forwards to (Step 20).

How the mail gets there: Target sends the code to a win account's Hide My Email address
(e.g. mastery.magma06@icloud.com). Apple forwards it to your Gmail and keeps that address in
the "To" line. So every code for every account lands in ONE Gmail inbox.

How the bot reads it: one background IMAP connection checks the inbox every few seconds,
reads only the headers of NEW code emails, and keeps a small list in memory:

    {"mastery.magma06@icloud.com": Code(code="055805", sent_at=...)}

A buyer's button press just looks in that list, so 1 or 100 presses cost the same one Gmail check.
Codes are never logged.

The same check also picks up Target ORDER CONFIRMATIONS ("Thanks for shopping with us! Here's your
order #:902003916437093."), so the bot can fill in the order number by itself (see confirmations.py).
Gmail sometimes puts these in Spam, so the watcher reads the Inbox AND the Spam folder.
"""
import asyncio
import datetime
import email
import email.header
import imaplib
import logging
import re
import time
from dataclasses import dataclass
from email.utils import getaddresses, parsedate_to_datetime

from raffler import config
from raffler.shared import util

log = logging.getLogger("raffler.mail")

# Words every Target sign-in email has in its subject:
#   "Enter code 055805 to sign in to your Target.com account"
SUBJECT_WORDS = "to sign in to your Target.com account"
# ...and every order confirmation:  "Thanks for shopping with us! Here's your order #:902003916437093."
CONFIRM_WORDS = "Thanks for shopping with us"
CONFIRM_REGEX = r"order\s*#\s*:?\s*(\d{6,20})"


@dataclass(frozen=True)
class Code:
    email: str      # the win account (the Hide My Email address)
    code: str       # e.g. "055805"
    sent_at: int    # unix time from the email's Date line (when Target sent it)
    uid: int = 0    # Gmail's message number: a higher one arrived later

    def newer_than(self, other: "Code | None") -> bool:
        """Buyers often ask Target for a new code when one is slow, and only the newest still works.
        Newest = latest Date; for two in the same second, the one that reached Gmail last."""
        return other is None or (self.sent_at, self.uid) > (other.sent_at, other.uid)


@dataclass(frozen=True)
class Confirmation:
    email: str      # the win account the order was placed on
    number: str     # the Target order number
    sent_at: int
    uid: int = 0
    folder: str = "INBOX"


# ═════════════════════════ reading one email (pure: no network, easy to test) ═════════════════════════

def _decode(value: str | None) -> str:
    """Headers can be encoded (=?UTF-8?...); turn them into plain text."""
    return str(email.header.make_header(email.header.decode_header(value or "")))


def _read(raw: bytes, words: str, regex: str) -> tuple[str, int, list[str]] | None:
    """(the number found in the subject, sent time, To addresses), or None if it isn't that kind of email."""
    msg = email.message_from_bytes(raw)
    subject = _decode(msg.get("Subject"))
    if words.lower() not in subject.lower():
        return None
    found = re.search(regex, subject, re.IGNORECASE)
    if not found:
        return None
    try:
        when = parsedate_to_datetime(msg.get("Date"))
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:  # a date marked "-0000" has no zone: it means UTC, not this computer's time
        when = when.replace(tzinfo=datetime.timezone.utc)
    # "Hide My Email <mastery.magma06@icloud.com>"  ->  "mastery.magma06@icloud.com"
    addresses = [addr.lower() for _, addr in getaddresses(msg.get_all("To", [])) if "@" in addr]
    return found.group(1), int(when.timestamp()), addresses


def parse_headers(raw: bytes, uid: int = 0) -> list[Code]:
    """The codes in one email's headers: one per address in its To line. [] if it isn't a code email."""
    got = _read(raw, SUBJECT_WORDS, config.CODE_REGEX)
    return [Code(addr, got[0], got[1], uid) for addr in got[2]] if got else []


def parse_confirmation(raw: bytes, uid: int = 0, folder: str = "INBOX") -> list[Confirmation]:
    """The order confirmation in one email's headers, one per To address. [] if it isn't one."""
    got = _read(raw, CONFIRM_WORDS, CONFIRM_REGEX)
    return [Confirmation(addr, got[0], got[1], uid, folder) for addr in got[2]] if got else []


# ═════════════════════════ the inbox watcher ═════════════════════════

class Watcher:
    """One IMAP connection and the list of recent codes. Use the single `watcher` below."""

    def __init__(self, host: str, user: str, password: str, seller: str = ""):
        self.host, self.user, self.password = host, user, password
        self.seller = seller                  # whose Gmail this is ("" = shared)
        self.codes: dict[str, Code] = {}      # account email -> newest code
        self.confirmations: list[Confirmation] = []   # found, not yet handled by the bot
        self.folders: list[str] | None = None  # INBOX and Spam, found once after logging in
        self.last_uid: dict[str, int] = {}    # folder -> the newest message already read there
        self.conn: imaplib.IMAP4_SSL | None = None
        self._running: asyncio.Task | None = None

    # --- what the bot calls ---

    async def check_now(self) -> None:
        """Read new code emails. If a check is already running, wait for it instead of starting
        another one: twenty buyers pressing at once share one Gmail check."""
        if self._running is None or self._running.done():
            self._running = asyncio.create_task(asyncio.to_thread(self._check))
        await asyncio.shield(self._running)

    def get(self, emails: list[str], now: int) -> Code | None:
        """The newest code (still inside the time window) for any of these account emails."""
        oldest = now - config.CODE_MAX_AGE_MINUTES * 60
        found = [c for e in emails if (c := self.codes.get(e.lower())) and c.sent_at >= oldest]
        return max(found, key=lambda c: (c.sent_at, c.uid), default=None)

    def take_confirmations(self) -> list[Confirmation]:
        """The order confirmations found since the last call (each one is handed out once)."""
        found, self.confirmations = self.confirmations, []
        return found

    # --- the Gmail conversation (runs in a worker thread so the bot never freezes) ---

    def _connect(self) -> imaplib.IMAP4_SSL:
        if self.conn is None:
            started = time.monotonic()
            self.conn = imaplib.IMAP4_SSL(self.host)
            self.conn.login(self.user, self.password)   # the password is never logged
            log.info("mail connected seller=%s user=%s ms=%d", self.seller or "-", util.mask_email(self.user),
                     (time.monotonic() - started) * 1000)
        return self.conn

    def _find_folders(self, conn) -> list[str]:
        """INBOX plus the Spam folder. Gmail marks Spam with \\Junk (its name changes with the language)."""
        folders = ["INBOX"]
        try:
            _, lines = conn.list()
            for line in lines or []:
                text = line.decode(errors="replace") if isinstance(line, bytes) else str(line)
                if "\\Junk" in text:
                    found = re.search(r'"([^"]+)"\s*$', text) or re.search(r"(\S+)\s*$", text)
                    folders.append(found.group(1))
                    break
        except (imaplib.IMAP4.error, AttributeError):
            pass
        log.info("mail folders seller=%s folders=%s", self.seller or "-", ",".join(folders))
        return folders

    def _check(self) -> None:
        started = time.monotonic()
        try:
            new = self._read_new()
        except (imaplib.IMAP4.abort, imaplib.IMAP4.error, OSError) as e:
            log.debug("mail check failed, reconnecting seller=%s err=%s", self.seller or "-", e)  # Mailboxes logs it
            self.conn = None                             # Gmail dropped us: start over once
            new = self._read_new()
        codes = [c for c in new if isinstance(c, Code)]
        for c in codes:
            if c.newer_than(self.codes.get(c.email)):  # a late, older code never replaces a newer one
                self.codes[c.email] = c
        self.confirmations += [c for c in new if isinstance(c, Confirmation)]
        self._forget_old()
        log.debug("mail check new_codes=%d new_confirmations=%d known=%d ms=%d", len(codes),
                  len(new) - len(codes), len(self.codes), (time.monotonic() - started) * 1000)

    def _read_new(self) -> list[Code | Confirmation]:
        conn = self._connect()
        conn.noop()                                      # lets Gmail tell us about new mail
        if self.folders is None:
            self.folders = self._find_folders(conn)
        found: list[Code | Confirmation] = []
        for folder in self.folders:
            found += self._read_folder(conn, folder)
        return found

    def _read_folder(self, conn, folder: str) -> list[Code | Confirmation]:
        conn.select(f'"{folder}"', readonly=True)        # read-only: the bot never changes your mail
        last = self.last_uid.get(folder)
        subjects = f'OR SUBJECT "{SUBJECT_WORDS}" SUBJECT "{CONFIRM_WORDS}"'
        if last is None:                                 # first check: just the last day
            day = time.strftime("%d-%b-%Y", time.gmtime(util.now() - 86400))
            query = f"(SINCE {day} {subjects})"
        else:                                            # later checks: only messages after the last one
            query = f"(UID {last + 1}:* {subjects})"
        _, data = conn.uid("SEARCH", None, query)
        uids = [int(u) for u in data[0].split() if last is None or int(u) > last]
        if not uids:
            return []
        # Only the three header lines we need – tiny, fast, and the email body is never downloaded.
        _, parts = conn.uid("FETCH", ",".join(map(str, uids)), "(BODY.PEEK[HEADER.FIELDS (TO SUBJECT DATE)])")
        found: list[Code | Confirmation] = []
        for part in parts:
            if isinstance(part, tuple):
                uid = _uid_of(part[0])
                found += parse_headers(part[1], uid) + parse_confirmation(part[1], uid, folder)
        self.last_uid[folder] = max(uids)
        return found

    def _forget_old(self) -> None:
        oldest = util.now() - config.CODE_MAX_AGE_MINUTES * 60
        self.codes = {e: c for e, c in self.codes.items() if c.sent_at >= oldest}


class Mailboxes:
    """Every seller's Gmail, used like ONE watcher: the bot asks for a code or a confirmation and
    gets it from whichever inbox it landed in. If one Gmail is down, the others still work."""

    def __init__(self, watchers: list[Watcher]):
        self.watchers = list(watchers)
        self._failures: dict[str, int] = {}

    def for_seller(self, name: str) -> Watcher | None:
        """This seller's own inbox (for matching payments to the seller who was paid)."""
        return next((w for w in self.watchers if w.seller.lower() == (name or "").lower()), None)

    async def check_now(self) -> None:
        """Check all inboxes at the same time. Raises only if every one of them failed."""
        results = await asyncio.gather(*(w.check_now() for w in self.watchers), return_exceptions=True)
        failed = 0
        for w, r in zip(self.watchers, results):
            key = w.seller or w.user
            if isinstance(r, Exception):
                failed += 1
                n = self._failures[key] = self._failures.get(key, 0) + 1
                if n in (1, 10) or n % 120 == 0:  # don't fill the log every 5 s
                    log.warning("mail check failed seller=%s failures=%d err=%r", w.seller or "-", n, r)
            elif self._failures.pop(key, 0):
                log.info("mail check ok again seller=%s", w.seller or "-")
        if self.watchers and failed == len(self.watchers):
            raise next(r for r in results if isinstance(r, Exception))

    def get(self, emails: list[str], now: int) -> Code | None:
        found = [c for w in self.watchers if (c := w.get(emails, now))]
        return max(found, key=lambda c: (c.sent_at, c.uid), default=None)

    def take_confirmations(self) -> list[Confirmation]:
        return [c for w in self.watchers for c in w.take_confirmations()]


def make(mailboxes: list[tuple[str, str, str, str]]) -> Mailboxes | None:
    """From config.MAILBOXES: one watcher per seller's Gmail. None when no Gmail is set."""
    if not mailboxes:
        return None
    return Mailboxes([Watcher(host, user, password, seller) for seller, host, user, password in mailboxes])


def _uid_of(fetch_line: bytes) -> int:
    """b'7 (UID 10453 BODY[HEADER.FIELDS ...] {123}' -> 10453"""
    found = re.search(rb"UID (\d+)", fetch_line)
    return int(found.group(1)) if found else 0


# Made once at start-up by bot.py from the sellers' Gmail settings in .env.
watcher: Mailboxes | Watcher | None = None
