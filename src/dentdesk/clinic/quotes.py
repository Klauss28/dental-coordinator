"""Personal quotes: drafted from what the patient asked for, set and approved by a dentist."""

import sqlite3


def draft_from_wishes(db: sqlite3.Connection, case: sqlite3.Row) -> int | None:
    """A first quote with the clinic's own prices, if the case has none yet. Returns its ID, or
    None when there is already one. Sets the stage to "quote". No commit."""
    return None


def panel(db: sqlite3.Connection, case: sqlite3.Row) -> dict:
    """What clinic/_quote.html needs. The case page passes it on as `quote`."""
    return {}
