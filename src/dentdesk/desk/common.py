"""Small helpers the desk routes share."""

import sqlite3
from datetime import datetime

from .. import config

STALE = "The patient wrote again. Read it first."


def begin(db: sqlite3.Connection) -> None:
    """Take the write lock first, inside `with db:`, so a check and its write can't be split."""
    db.execute("BEGIN IMMEDIATE")


def last_in_id(db: sqlite3.Connection, case_id: int) -> int:
    """The newest message from the patient. Forms carry it, to notice a patient who wrote again."""
    row = db.execute(
        "SELECT COALESCE(MAX(id), 0) AS n FROM messages WHERE case_id = ? AND direction = 'in'",
        (case_id,),
    ).fetchone()
    return row["n"]


def parse_time(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=config.TIMEZONE)


def patient_label(case: sqlite3.Row) -> str:
    return case["name"] or f"+{case['phone']}"


def when_text(value: str | None) -> str:
    """'today 14:05', 'yesterday 09:12' or '28 Dec, 14:05'."""
    if not value:
        return "never"
    moment = parse_time(value).astimezone(config.TIMEZONE)
    days = (config.today() - moment.date()).days
    if days == 0:
        return f"today {moment:%H:%M}"
    if days == 1:
        return f"yesterday {moment:%H:%M}"
    return f"{moment:%d %b, %H:%M}"
