"""Who did what. Never put a name, a phone number or message text in here."""

import sqlite3

from . import config

# The only actions there are, with the words the activity page shows.
ACTIONS = {
    "sign_in": "Signed in",
    "sign_out": "Signed out",
    "open_case": "Opened a case",
    "open_file": "Opened an X-ray",
    "send": "Approved and sent a message",
    "discard": "Discarded a draft",
    "approve_quote": "Approved a quote",
    "approve_price": "Approved a price entry",
    "change_price": "Changed a price entry",
    "auto_price": "Price answer sent from the price folder",
    "edit_case": "Changed the details of a case",
    "consent": "Recorded or removed consent",
    "make_link": "Made an upload link",
    "withdraw_link": "Withdrew an upload link",
    "change_visits": "Changed the visits",
    "settings": "Changed the settings",
    "export": "Exported a patient's data",
    "delete": "Deleted a patient's data",
}


def record(
    db: sqlite3.Connection,
    clinic_id: int,
    user_id: int | None,
    action: str,
    case_id: int | None = None,
) -> None:
    """Does not commit. user_id is None for what the software did by itself."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action}")
    db.execute(
        "INSERT INTO activity (clinic_id, user_id, action, case_id, at) VALUES (?, ?, ?, ?, ?)",
        (clinic_id, user_id, action, case_id, config.stamp()),
    )
