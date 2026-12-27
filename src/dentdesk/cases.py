"""Patients and their cases. Every lookup takes the clinic, so one clinic can't reach another's.

None of these functions commits; the caller wraps the action in `with db:`."""

import sqlite3

from fastapi import HTTPException

from . import config
from .notices import NOTICE_VERSION

LANGUAGES = ("it", "fr", "en")
STAGES = {
    "new": "New",
    "collecting": "Collecting details",
    "quote": "Quote to check",
    "sent": "Quote sent",
    "booked": "Visits booked",
    "aftercare": "Aftercare",
    "closed": "Closed",
}


def get(db: sqlite3.Connection, clinic_id: int, case_id: int) -> sqlite3.Row:
    """The case, or a 404 that is the same for a missing case and for another clinic's case."""
    row = db.execute(
        "SELECT * FROM cases WHERE id = ? AND clinic_id = ?", (case_id, clinic_id)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="There is no such case.")
    return row


def clinic(db: sqlite3.Connection, clinic_id: int) -> sqlite3.Row:
    return db.execute("SELECT * FROM clinics WHERE id = ?", (clinic_id,)).fetchone()


def find_or_create(db: sqlite3.Connection, clinic_id: int, phone: str) -> int:
    db.execute(
        "INSERT OR IGNORE INTO cases (clinic_id, phone, created_at) VALUES (?, ?, ?)",
        (clinic_id, phone, config.stamp()),
    )
    return db.execute(
        "SELECT id FROM cases WHERE clinic_id = ? AND phone = ?", (clinic_id, phone)
    ).fetchone()["id"]


def set_stage(db: sqlite3.Connection, case_id: int, stage: str) -> None:
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage}")
    db.execute("UPDATE cases SET stage = ? WHERE id = ?", (stage, case_id))


def advance(db: sqlite3.Connection, case_id: int, stage: str) -> None:
    """Move forward to a stage. A case that is already further, or closed, stays where it is."""
    order = list(STAGES)
    now = db.execute("SELECT stage FROM cases WHERE id = ?", (case_id,)).fetchone()["stage"]
    if order.index(stage) > order.index(now):
        set_stage(db, case_id, stage)


def flag(db: sqlite3.Connection, case_id: int, reason: str, urgent: bool = False) -> None:
    """The desk has to look at this case."""
    db.execute(
        """UPDATE cases SET needs_desk = 1, desk_reason = ?, urgent = MAX(urgent, ?)
           WHERE id = ?""",
        (reason, int(urgent), case_id),
    )


def unflag(db: sqlite3.Connection, case_id: int) -> None:
    db.execute(
        "UPDATE cases SET needs_desk = 0, desk_reason = '', urgent = 0 WHERE id = ?", (case_id,)
    )


def give_consent(db: sqlite3.Connection, case_id: int, source: str) -> None:
    """Keeps the first consent when there already is one."""
    db.execute(
        """UPDATE cases SET consent_at = ?, consent_version = ?, consent_source = ?
           WHERE id = ? AND consent_at IS NULL""",
        (config.stamp(), NOTICE_VERSION, source, case_id),
    )


def remove_consent(db: sqlite3.Connection, case_id: int) -> None:
    """After this a yes counts only as the answer to a new question."""
    db.execute(
        """UPDATE cases SET consent_at = NULL, consent_version = NULL, consent_source = NULL,
           asked_before = (SELECT COALESCE(MAX(id), 0) FROM messages WHERE case_id = cases.id)
           WHERE id = ?""",
        (case_id,),
    )
