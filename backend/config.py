"""Settings for the Raffler bot. Most can be changed in the .env file."""
import os

from dotenv import load_dotenv

load_dotenv()

TOKEN = os.environ.get("DISCORD_TOKEN", "")
GUILD_ID = int(os.environ.get("GUILD_ID", "0"))
TIMEZONE = os.environ.get("TIMEZONE", "America/Chicago")
DB_PATH = os.environ.get("DB_PATH", "raffler.db")

# How long checked-out items are held while the buyer pays (minutes).
HOLD_MINUTES = int(os.environ.get("HOLD_MINUTES", "120"))
# How long a buyer has to check out on Target after getting the login (minutes).
LOGIN_WINDOW_MINUTES = int(os.environ.get("LOGIN_WINDOW_MINUTES", "120"))
# Default per-person limit for new products.
DEFAULT_LIMIT = int(os.environ.get("DEFAULT_LIMIT", "3"))
# Replacement accounts per order when Target cancels (then refund).
MAX_REPLACEMENTS = int(os.environ.get("MAX_REPLACEMENTS", "2"))
# Drop Alerts role is pinged at most once per this many minutes.
DROP_PING_COOLDOWN_MINUTES = int(os.environ.get("DROP_PING_COOLDOWN_MINUTES", "30"))

# key: (display name, where to send)
PAYMENT_METHODS = {
    "paypal": ("PayPal", os.environ.get("PAYPAL_HANDLE", "@KietNguyenX")),
    "venmo": ("Venmo", os.environ.get("VENMO_HANDLE", "@kietcr321")),
    "zelle": ("Zelle", os.environ.get("ZELLE_HANDLE", "-KietNguyen")),
    "cashapp": ("Cash App", os.environ.get("CASHAPP_HANDLE", "$KietNguyen05")),
}

# Discord user IDs that always count as admin (comma-separated), e.g. ADMIN_IDS=123,456
ADMIN_IDS = {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}

STAFF_ROLE =os.environ.get("STAFF_ROLE", "Staff")
ALERT_ROLE = os.environ.get("ALERT_ROLE", "Drop Alerts")
STORE_NAME = "Raffle Winners"
FOOTER = "Raffle Winners · Target raffle wins, checked out by you"
RETAILER = "Target"
