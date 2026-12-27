"""Private upload links. The address holds a random token; the database keeps only its hash.

A link works for 14 days, takes at most 10 pictures, and stops working when the desk withdraws
it, when the case is closed and when the case is gone. None of these functions commits."""

import re
import secrets
import sqlite3
from datetime import datetime, timedelta

from .. import config
from ..auth import token_hash

DAYS = 14
MAX_PICTURES = 10


def make(db: sqlite3.Connection, case: sqlite3.Row) -> str:
    """Withdraw older links of the case, make a new one, return its full address. No commit."""
    withdraw(db, case["id"])
    token = secrets.token_urlsafe(32)
    now = config.now()
    db.execute(
        """INSERT INTO upload_links (clinic_id, case_id, token_hash, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?)""",
        (
            case["clinic_id"],
            case["id"],
            token_hash(token),
            now.isoformat(timespec="seconds"),
            (now + timedelta(days=DAYS)).isoformat(timespec="seconds"),
        ),
    )
    return f"{config.base_url()}/u/{token}"


def withdraw(db: sqlite3.Connection, case_id: int) -> None:
    """No upload link of this case works any more. No commit."""
    db.execute("UPDATE upload_links SET revoked = 1 WHERE case_id = ? AND revoked = 0", (case_id,))


def withdraw_in(db: sqlite3.Connection, case_id: int, text: str) -> None:
    """The links written in this text stop working: the draft that held them was thrown away."""
    for token in re.findall(r"/u/([A-Za-z0-9_-]{20,})", text):
        db.execute(
            "UPDATE upload_links SET revoked = 1 WHERE case_id = ? AND token_hash = ?",
            (case_id, token_hash(token)),
        )


def state(db: sqlite3.Connection, case_id: int) -> sqlite3.Row | None:
    """The link that works now, or None. For the case page."""
    rows = db.execute(
        """SELECT l.* FROM upload_links l JOIN cases c ON c.id = l.case_id
           WHERE l.case_id = ? AND l.revoked = 0 AND l.uploads < ? AND c.stage != 'closed'
           ORDER BY l.id DESC""",
        (case_id, MAX_PICTURES),
    ).fetchall()
    return next((row for row in rows if not _ended(row)), None)


def _ended(link: sqlite3.Row) -> bool:
    return datetime.fromisoformat(link["expires_at"]) <= config.now()


def case_of(db: sqlite3.Connection, link: sqlite3.Row) -> sqlite3.Row | None:
    """The case of a link that works, or None: withdrawn, ended, or of a closed case."""
    if link["revoked"] or _ended(link):
        return None
    case = db.execute(
        "SELECT * FROM cases WHERE id = ? AND clinic_id = ?", (link["case_id"], link["clinic_id"])
    ).fetchone()
    return None if case is None or case["stage"] == "closed" else case


def lookup(db: sqlite3.Connection, token: str) -> tuple[sqlite3.Row, sqlite3.Row] | None:
    """The link and its case for a token that works, or None for every other token: unknown,
    ended, withdrawn, or of a closed case. A link that is full still opens its page."""
    if not token or len(token) > 200:
        return None
    link = db.execute(
        "SELECT * FROM upload_links WHERE token_hash = ?", (token_hash(token),)
    ).fetchone()
    case = case_of(db, link) if link else None
    return (link, case) if case else None
