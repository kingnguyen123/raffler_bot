"""Settings for the Raffler bot, read from the .env file.

Every setting has a default, so the bot starts with only DISCORD_TOKEN and
GUILD_ID set. Call check() at start-up to stop early when those are missing.
"""
import os

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    """Read a whole number, falling back to the default when blank or not a number."""
    value = os.environ.get(name, "").strip()
    return int(value) if value.isdigit() else default


# --- Discord ---
TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()
GUILD_ID = _int("GUILD_ID", 0)
# Discord user IDs that always count as admin (comma-separated), e.g. ADMIN_IDS=123,456
ADMIN_IDS = {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
STAFF_ROLE = os.environ.get("STAFF_ROLE", "Staff")
ALERT_ROLE = os.environ.get("ALERT_ROLE", "Drop Alerts")

# --- General ---
DB_PATH = os.environ.get("DB_PATH", "raffler.db")
# INFO normally, DEBUG while hunting a bug.
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").strip().upper() or "INFO"
# The store's timezone: used to read times staff type ("8pm") and to show times.
TIMEZONE = "America/Chicago"

# --- Order rules (change here, then restart the bot) ---
# How long checked-out items are held while the buyer pays (minutes).
HOLD_MINUTES = 600
# How long a buyer has to check out on Target after getting the login (minutes).
LOGIN_WINDOW_MINUTES = 120
# Send the login by itself as soon as a raffle order is paid (verified, paid with credit, or a new
# account after a Target cancel). False = staff press Send login, like before.
AUTO_SEND_LOGIN = True
# Default per-person limit for new products.
DEFAULT_LIMIT = 3
# Replacement accounts per order when Target cancels (then refund).
MAX_REPLACEMENTS = 2
# Drop Alerts role is pinged at most once per this many minutes.
DROP_PING_COOLDOWN_MINUTES = 30
# Staff get one reminder when an order waits this long for Verify payment or Send login / Ship (minutes).
QUEUE_REMIND_MINUTES = 30

# --- Payment ---
# Sellers live in the database (sellers table). The SELLER_* lines in .env only fill it the first
# time the bot starts with Step 19; after that, change handles with /payment edit and switch who
# gets paid with /payment use (or the button on the queue summary) – no restart needed.
# key: (display name, where to send). A blank handle hides that method.
_SELLER_1_HANDLES = {
    "paypal": ("PayPal", os.environ.get("SELLER_1_PAYPAL", "@KietNguyenX")),
    "venmo": ("Venmo", os.environ.get("SELLER_1_VENMO", "@kietcr321")),
    "zelle": ("Zelle", os.environ.get("SELLER_1_ZELLE", "-KietNguyen")),
    "cashapp": ("Cash App", os.environ.get("SELLER_1_CASHAPP", "$KietNguyen05")),
}
PAYMENT_METHODS = {key: (name, handle.strip()) for key, (name, handle) in _SELLER_1_HANDLES.items() if handle.strip()}


def _seller_from_env(n: int, defaults: dict[str, str] | None = None) -> tuple[str, dict[str, str]] | None:
    name = os.environ.get(f"SELLER_{n}_NAME", "").strip() or (f"Seller {n}" if defaults else "")
    if not name:
        return None
    keys = ("paypal", "venmo", "zelle", "cashapp")
    return name, {k: os.environ.get(f"SELLER_{n}_{k.upper()}", (defaults or {}).get(k, "")).strip() for k in keys}


# [(name, {method: handle})] – read once by migration 006 to create the sellers.
SELLERS_FROM_ENV = [s for s in (_seller_from_env(1, {k: h for k, (_, h) in _SELLER_1_HANDLES.items()}),
                                _seller_from_env(2)) if s]
# Who gets paid when the sellers are first created.
DEFAULT_SELLER = os.environ.get("DEFAULT_SELLER", "").strip()

# --- Each seller's Gmail: sign-in codes and Target confirmations (Step 20) ---
# SELLER_1_MAIL_USER / SELLER_1_MAIL_APP_PASSWORD belong to SELLER_1_NAME, and so on. The bot reads
# every seller's inbox (read-only), so a code or confirmation is found whichever Gmail it landed in.
# Codes are matched by subject and the To address, because Hide My Email rewrites the sender.
# The old single MAIL_USER / MAIL_APP_PASSWORD still works, as an inbox shared by everyone.
MAIL_IMAP_HOST = os.environ.get("MAIL_IMAP_HOST", "imap.gmail.com")
MAIL_USER = os.environ.get("MAIL_USER", "").strip()
MAIL_APP_PASSWORD = os.environ.get("MAIL_APP_PASSWORD", "").replace(" ", "")


def _mailboxes(env) -> list[tuple[str, str, str, str]]:
    """[(seller name, IMAP host, Gmail address, app password)] for every seller with a Gmail set.
    Seller "" = the old shared inbox. Spaces in an app password ("abcd efgh ...") are removed."""
    found = []
    for n in (1, 2):
        user = env.get(f"SELLER_{n}_MAIL_USER", "").strip()
        password = env.get(f"SELLER_{n}_MAIL_APP_PASSWORD", "").replace(" ", "")
        if user and password:
            name = env.get(f"SELLER_{n}_NAME", "").strip() or f"Seller {n}"
            found.append((name, env.get(f"SELLER_{n}_MAIL_IMAP_HOST", "").strip() or "imap.gmail.com",
                          user, password))
    user, password = env.get("MAIL_USER", "").strip(), env.get("MAIL_APP_PASSWORD", "").replace(" ", "")
    if user and password and user.lower() not in {m[2].lower() for m in found}:
        found.append(("", env.get("MAIL_IMAP_HOST", "").strip() or "imap.gmail.com", user, password))
    return found


MAILBOXES = _mailboxes(os.environ)
# No code this many minutes after "Get sign-in code"? The buyer is told to tap Resend code on Target.
CODE_WAIT_MINUTES = 3
CODE_REGEX = os.environ.get("CODE_REGEX", r"\b(\d{6})\b")
CODE_MAX_AGE_MINUTES = _int("CODE_MAX_AGE_MINUTES", 15)

# --- Store text ---
STORE_NAME = "Raffle Winners"
FOOTER = "Raffle Winners · Target raffle wins, checked out by you"
RETAILER = "Target"


def check() -> None:
    """Stop the bot with a clear message when a required setting is missing."""
    missing = []
    if not TOKEN:
        missing.append("DISCORD_TOKEN (the bot token from the Developer Portal)")
    if not GUILD_ID:
        missing.append("GUILD_ID (right-click your server > Copy Server ID)")
    if not PAYMENT_METHODS:
        missing.append("at least one SELLER_1_* payment handle")
    if missing:
        raise SystemExit("Missing settings in .env:\n  - " + "\n  - ".join(missing))
