"""Shipping addresses for in-hand items, stored on the order as JSON.

An address is personal: show it only on the buyer's own card and the staff card, and never log it.
"""
import json

FIELDS = ("name", "line1", "line2", "city", "state_zip")


def pack(name: str, line1: str, line2: str, city: str, state_zip: str) -> str:
    """The JSON stored in orders.ship_address. Raises ValueError if a required part is missing."""
    parts = {"name": name, "line1": line1, "line2": line2, "city": city, "state_zip": state_zip}
    parts = {k: " ".join(str(v or "").split()) for k, v in parts.items()}
    missing = [k for k in ("name", "line1", "city", "state_zip") if not parts[k]]
    if missing:
        raise ValueError("Please fill in your name, street address, city, and state and ZIP.")
    return json.dumps(parts)


def unpack(text: str | None) -> dict:
    """The parts of a stored address (empty strings when there is none)."""
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        data = {}
    return {k: str(data.get(k) or "") for k in FIELDS}


def lines(text: str | None) -> str:
    """The address as it goes on a parcel, one part per line."""
    a = unpack(text)
    if not a["name"]:
        return "—"
    return "\n".join(x for x in (a["name"], a["line1"], a["line2"], f"{a['city']}, {a['state_zip']}") if x)
