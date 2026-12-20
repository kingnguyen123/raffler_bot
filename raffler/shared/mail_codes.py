"""Target sign-in codes, read from the Gmail inbox that Hide My Email forwards to (Step 20).

How the mail gets there: Target sends the code to a win account's Hide My Email address
(e.g. mastery.magma06@icloud.com). Apple forwards it to your Gmail and keeps that address in
the "To" line. So every code for every account lands in ONE Gmail inbox.

How the bot reads it: one background IMAP connection checks the inbox every few seconds,
reads only the headers of NEW code emails, and keeps a small list in memory:

    {"mastery.magma06@icloud.com": Code(code="055805", sent_at=...)}

A buyer's button press just looks in that list, so 1 or 100 presses cost the same one Gmail check.
Codes are never logged.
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


# ═════════════════════════ reading one email (pure: no network, easy to test) ═════════════════════════

def _decode(value: str | None) -> str:
    """Headers can be encoded (=?UTF-8?...); turn them into plain text."""
    return str(email.header.make_header(email.header.decode_header(value or "")))


def parse_headers(raw: bytes, uid: int = 0) -> list[Code]:
    """The codes in one email's headers: one per address in its To line. [] if it isn't a code email."""
    msg = email.message_from_bytes(raw)
    subject = _decode(msg.get("Subject"))
    if SUBJECT_WORDS.lower() not in subject.lower():
        return []
    found = re.search(config.CODE_REGEX, subject)
    if not found:
        return []
    try:
        when = parsedate_to_datetime(msg.get("Date"))
    except (TypeError, ValueError):
        return []
    if when.tzinfo is None:  # a date marked "-0000" has no zone: it means UTC, not this computer's time
        when = when.replace(tzinfo=datetime.timezone.utc)
    sent_at = int(when.timestamp())
    # "Hide My Email <mastery.magma06@icloud.com>"  ->  "mastery.magma06@icloud.com"
    addresses = [addr.lower() for _, addr in getaddresses(msg.get_all("To", [])) if "@" in addr]
    return [Code(addr, found.group(1), sent_at, uid) for addr in addresses]


# ═════════════════════════ the inbox watcher ═════════════════════════

class Watcher:
    """One IMAP connection and the list of recent codes. Use the single `watcher` below."""

    def __init__(self, host: str, user: str, password: str):
        self.host, self.user, self.password = host, user, password
        self.codes: dict[str, Code] = {}      # account email -> newest code
        self.last_uid: int | None = None      # the newest message already read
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

    # --- the Gmail conversation (runs in a worker thread so the bot never freezes) ---

    def _connect(self) -> imaplib.IMAP4_SSL:
        if self.conn is None:
            started = time.monotonic()
            self.conn = imaplib.IMAP4_SSL(self.host)
            self.conn.login(self.user, self.password)   # the password is never logged
            self.conn.select("INBOX", readonly=True)    # read-only: the bot never changes your mail
            log.info("mail connected user=%s ms=%d", util.mask_email(self.user),
                     (time.monotonic() - started) * 1000)
        return self.conn

    def _check(self) -> None:
        started = time.monotonic()
        try:
            new = self._read_new()
        except (imaplib.IMAP4.abort, imaplib.IMAP4.error, OSError) as e:
            log.warning("mail check failed, reconnecting err=%s", e)
            self.conn = None                             # Gmail dropped us: start over once
            new = self._read_new()
        for c in new:
            if c.newer_than(self.codes.get(c.email)):  # a late, older code never replaces a newer one
                self.codes[c.email] = c
        self._forget_old()
        log.debug("mail check new_codes=%d known=%d ms=%d", len(new), len(self.codes),
                  (time.monotonic() - started) * 1000)

    def _read_new(self) -> list[Code]:
        conn = self._connect()
        conn.noop()                                      # lets Gmail tell us about new mail
        if self.last_uid is None:                        # first check: just the last day
            day = time.strftime("%d-%b-%Y", time.gmtime(util.now() - 86400))
            query = f'(SINCE {day} SUBJECT "{SUBJECT_WORDS}")'
        else:                                            # later checks: only messages after the last one
            query = f'(UID {self.last_uid + 1}:* SUBJECT "{SUBJECT_WORDS}")'
        _, data = conn.uid("SEARCH", None, query)
        uids = [int(u) for u in data[0].split() if self.last_uid is None or int(u) > self.last_uid]
        if not uids:
            return []
        # Only the three header lines we need – tiny, fast, and the email body is never downloaded.
        _, parts = conn.uid("FETCH", ",".join(map(str, uids)), "(BODY.PEEK[HEADER.FIELDS (TO SUBJECT DATE)])")
        codes = [c for part in parts if isinstance(part, tuple)
                 for c in parse_headers(part[1], _uid_of(part[0]))]
        self.last_uid = max(uids)
        return codes

    def _forget_old(self) -> None:
        oldest = util.now() - config.CODE_MAX_AGE_MINUTES * 60
        self.codes = {e: c for e, c in self.codes.items() if c.sent_at >= oldest}


def _uid_of(fetch_line: bytes) -> int:
    """b'7 (UID 10453 BODY[HEADER.FIELDS ...] {123}' -> 10453"""
    found = re.search(rb"UID (\d+)", fetch_line)
    return int(found.group(1)) if found else 0


# Made once at start-up by bot.py when MAIL_USER and MAIL_APP_PASSWORD are in .env.
watcher: Watcher | None = None
