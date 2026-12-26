"""Private upload links. The address holds a random token; the database keeps only its hash."""

import sqlite3


def make(db: sqlite3.Connection, case: sqlite3.Row) -> str:
    """Withdraw older links of the case, make a new one, return its full address. No commit."""
    raise NotImplementedError


def withdraw(db: sqlite3.Connection, case_id: int) -> None:
    """No upload link of this case works any more. No commit."""
    raise NotImplementedError


def state(db: sqlite3.Connection, case_id: int) -> sqlite3.Row | None:
    """The link that works now, or None. For the case page."""
    return None
