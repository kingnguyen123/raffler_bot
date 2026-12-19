"""Pure helpers with no Discord import, so logic files and tests can use them.

now() is the only place that reads the clock. Tests replace it to move time,
so call it as util.now() (not `from ... import now`) where tests need control.
"""
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from raffler import config

TZ = ZoneInfo(config.TIMEZONE)


def now() -> int:
    """Current time as a Unix timestamp in whole seconds."""
    return int(time.time())


def money(cents: int) -> str:
    """1999 -> $19.99"""
    return f"${cents / 100:,.2f}"


def parse_money(s: str) -> int:
    """'$1,234.50' -> 123450 cents. Raises ValueError on bad or negative input."""
    s = s.strip().replace("$", "").replace(",", "")
    cents = round(float(s) * 100)
    if cents < 0:
        raise ValueError("negative amount")
    return cents


_TIME_FORMATS = (
    "%Y-%m-%d %H:%M", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %I %p", "%Y-%m-%d %H:%M:%S",
    "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %I %p",
    "%m/%d %H:%M", "%m/%d %I:%M %p", "%m/%d %I %p",
)


def parse_time(s: str) -> int:
    """Read a date/time in the store's time zone, e.g. 2026-12-07 10:00 AM or 12/7 10am."""
    s = re.sub(r"\s+", " ", s.strip())
    s = re.sub(r"(?i)\s*([ap])\.?m\.?$", lambda m: " " + m.group(1).upper() + "M", s)
    year = datetime.fromtimestamp(now(), TZ).year
    for fmt in _TIME_FORMATS:
        # No year typed: add this year before parsing, so 2/29 works in a leap year.
        text, f = (s, fmt) if "%Y" in fmt else (f"{year} {s}", f"%Y {fmt}")
        try:
            dt = datetime.strptime(text, f)
        except ValueError:
            continue
        return int(dt.replace(tzinfo=TZ).timestamp())
    raise ValueError(f"couldn't read the time “{s}”. Use e.g. 2026-12-07 10:00 AM")


def norm(name: str | None) -> str:
    """Product names compared loosely: '  Pokémon   TCG ' -> 'pokémon tcg'."""
    return re.sub(r"\s+", " ", name or "").strip().lower()


def short(name: str) -> str:
    """Shorten long product names: 'Pokémon Trading Card Game: X' -> 'Pokémon TCG: X'."""
    return (name.replace("Pokémon Trading Card Game:", "Pokémon TCG:")
            .replace("Pokemon Trading Card Game:", "Pokémon TCG:")
            .replace("One Piece Trading Card Game:", "One Piece TCG:").strip())


def bar(left: int, total: int) -> str:
    """Stock bar of 10 blocks, e.g. 3 of 10 left -> ▰▰▰▱▱▱▱▱▱▱. Never empty while any are left."""
    total = max(total, left, 1)
    filled = round(left / total * 10)
    if left and filled == 0:
        filled = 1
    return "▰" * filled + "▱" * (10 - filled)


def urgency(t: int) -> str:
    """Colour dot for a deadline: red under 1 hour, orange under 6 hours, else green."""
    left = t - now()
    return "🔴" if left < 3600 else "🟠" if left < 6 * 3600 else "🟢"


def mask_email(email: str | None) -> str:
    """kietnguyen@gmail.com -> kietn***@gmail.com. Use in every log line."""
    if not email or "@" not in email:
        return email or "-"
    name, domain = email.split("@", 1)
    return f"{name[:5]}***@{domain}"
