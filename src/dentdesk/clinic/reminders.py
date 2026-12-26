"""Aftercare reminders. A due one becomes a draft; a person decides whether it goes out."""

import sqlite3


def make_due(db: sqlite3.Connection, clinic_id: int) -> int:
    """Turn reminders that are due into drafts. Safe to call often. Commits by itself.
    Returns how many drafts were made."""
    return 0


def panel(db: sqlite3.Connection, case: sqlite3.Row) -> dict:
    """What clinic/_reminders.html needs. The case page passes it on as `aftercare`."""
    return {}
