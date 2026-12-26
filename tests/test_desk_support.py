"""Helpers for the desk tests. No tests in here."""

import re
import sqlite3

import pytest

from dentdesk import auth, config, outbox
from dentdesk.patient import links

LINK = "http://127.0.0.1:8050/u/DEMO-TOKEN"


@pytest.fixture(autouse=True)
def quick_passwords(monkeypatch):
    """Cheaper password hashing, so the suite takes seconds. Import this into a test module."""
    monkeypatch.setitem(auth._SCRYPT, "n", 2**4)


def seen_of(html: str) -> str:
    """The 'last message seen' value a page puts in its forms."""
    return re.search(r'name="seen" value="(\d+)"', html).group(1)


def patient_writes(db: sqlite3.Connection, case: sqlite3.Row, text: str = "Una domanda") -> int:
    with db:
        cursor = db.execute(
            """INSERT INTO messages (clinic_id, case_id, direction, author, text, status,
               created_at) VALUES (?, ?, 'in', 'patient', ?, 'received', ?)""",
            (case["clinic_id"], case["id"], text, config.stamp()),
        )
        db.execute("UPDATE cases SET last_in_at = ? WHERE id = ?", (config.stamp(), case["id"]))
    return cursor.lastrowid


def draft(db: sqlite3.Connection, case: sqlite3.Row, text: str = "Bozza", **kwargs) -> int:
    with db:
        return outbox.add_draft(db, case, text, **kwargs)


def fake_links(monkeypatch) -> list:
    """The upload link belongs to another part. Here it is a stand-in that records what happens."""
    calls = []

    def make(db, case):
        calls.append(("make", case["id"]))
        return LINK

    def withdraw(db, case_id):
        calls.append(("withdraw", case_id))

    monkeypatch.setattr(links, "make", make)
    monkeypatch.setattr(links, "withdraw", withdraw)
    return calls


def delivered(db: sqlite3.Connection, case_id: int) -> list[str]:
    return [
        row["text"]
        for row in db.execute(
            "SELECT text FROM deliveries WHERE case_id = ? ORDER BY id", (case_id,)
        )
    ]


def activity(db: sqlite3.Connection, action: str) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM activity WHERE action = ? ORDER BY id", (action,)).fetchall()
