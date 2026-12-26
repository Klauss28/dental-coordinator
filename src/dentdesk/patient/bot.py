"""What happens when a patient writes: details are collected, a reply is drafted, and a price
question gets the clinic's list price."""

import sqlite3


def handle(db: sqlite3.Connection, case_id: int, message_id: int) -> None:
    """React to one stored message. Commits by itself. Never raises for odd patient text."""
    raise NotImplementedError
