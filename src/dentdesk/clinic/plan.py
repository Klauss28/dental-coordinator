"""The trip, the visits and the calendar."""

import sqlite3


def panel(db: sqlite3.Connection, case: sqlite3.Row) -> dict:
    """What clinic/_plan.html needs. The case page passes it on as `plan`."""
    return {}


def forget_case(db: sqlite3.Connection, case_id: int) -> None:
    """Take the visits of a case out of the calendar, before the case is deleted. No commit."""
