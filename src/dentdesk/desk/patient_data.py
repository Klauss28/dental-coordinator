"""One patient's data: export it as a ZIP, delete it for good, and list who is past retention."""

import calendar
import json
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from .. import audit, auth, cases, config, storage
from ..clinic import plan
from ..db import get_db
from ..web.render import page
from .common import begin, parse_time, patient_label
from .file_routes import SUFFIX

router = APIRouter()


def _rows(db: sqlite3.Connection, sql: str, *args) -> list[dict]:
    return [dict(row) for row in db.execute(sql, args)]


def _collect(db: sqlite3.Connection, case: sqlite3.Row) -> dict:
    """Everything the database holds on this patient. No staff names, no upload-link hashes."""
    case_id = case["id"]
    messages = _rows(
        db,
        """SELECT m.id, m.direction, m.kind, m.author, m.text, m.status, m.note, m.quote_id,
           m.reminder_id, m.created_at, m.sent_at, u.role AS approved_by_role
           FROM messages m LEFT JOIN users u ON u.id = m.approved_by
           WHERE m.case_id = ? ORDER BY m.id""",
        case_id,
    )
    for message in messages:
        message["prices"] = _rows(
            db,
            """SELECT p.code, mp.revision, mp.quantity FROM message_prices mp
               JOIN prices p ON p.id = mp.price_id WHERE mp.message_id = ?""",
            message["id"],
        )
    quotes = _rows(
        db,
        """SELECT q.id, q.version, q.status, q.note, q.valid_until, q.created_at, q.approved_at,
           u.role AS approved_by_role FROM quotes q LEFT JOIN users u ON u.id = q.approved_by
           WHERE q.case_id = ? ORDER BY q.version""",
        case_id,
    )
    for quote in quotes:
        quote["lines"] = _rows(
            db,
            """SELECT position, description, quantity, unit_price_cents FROM quote_lines
               WHERE quote_id = ? ORDER BY position""",
            quote["id"],
        )
    return {
        "case": dict(case),
        "wishes": _rows(
            db,
            """SELECT p.code, p.name_en, w.quantity FROM wishes w JOIN prices p ON p.id = w.price_id
               WHERE w.case_id = ? ORDER BY p.code""",
            case_id,
        ),
        "messages": messages,
        "deliveries": _rows(
            db, "SELECT message_id, phone, sent_at FROM deliveries WHERE case_id = ?", case_id
        ),
        "quotes": quotes,
        "trip": {
            "travel_text": case["travel_text"],
            "arrive_on": case["arrive_on"],
            "leave_on": case["leave_on"],
        },
        "visits": _rows(
            db,
            """SELECT starts_at, minutes, purpose, status FROM visits WHERE case_id = ?
               ORDER BY starts_at""",
            case_id,
        ),
        "reminders": _rows(
            db,
            """SELECT r.due_on, r.status, a.days_after FROM reminders r
               JOIN aftercare_rules a ON a.id = r.rule_id WHERE r.case_id = ? ORDER BY r.due_on""",
            case_id,
        ),
        "upload_links": _rows(
            db,
            "SELECT created_at, expires_at, revoked, uploads FROM upload_links WHERE case_id = ?",
            case_id,
        ),
        "activity": _rows(
            db, "SELECT action, at FROM activity WHERE case_id = ? ORDER BY id", case_id
        ),
    }


def _conversation(case: sqlite3.Row, messages: list[dict]) -> str:
    lines = [f"Conversation with {patient_label(case)}", ""]
    for message in messages:
        moment = message["sent_at"] or message["created_at"]
        stamp = f"{parse_time(moment):%Y-%m-%d %H:%M}"
        who = "Patient" if message["direction"] == "in" else "Clinic"
        mark = {"draft": " (draft, never sent)", "discarded": " (discarded draft, never sent)"}
        lines.append(f"[{stamp}] {who}{mark.get(message['status'], '')}:")
        lines.append(message["text"])
        lines.append("")
    return "\n".join(lines)


def _zip(db: sqlite3.Connection, case: sqlite3.Row, files: list[sqlite3.Row]):
    data = _collect(db, case)
    spool = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)  # noqa: SIM115
    with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as archive:
        pictures = []
        for number, row in enumerate(files, start=1):
            name = f"pictures/picture-{number}.{SUFFIX[row['media_type']]}"
            entry = {
                "file": name,
                "media_type": row["media_type"],
                "size": row["size"],
                "source": row["source"],
                "received_at": row["created_at"],
            }
            try:
                archive.writestr(name, storage.path_of(row).read_bytes(), zipfile.ZIP_STORED)
            except OSError:
                entry["file"] = None  # the picture is no longer on the disk
            pictures.append(entry)
        data["pictures"] = pictures
        archive.writestr("patient.json", json.dumps(data, indent=2, ensure_ascii=False))
        archive.writestr("conversation.txt", _conversation(case, data["messages"]))
    spool.seek(0)
    return spool


def _stream(spool) -> Iterator[bytes]:
    try:
        while chunk := spool.read(65536):
            yield chunk
    finally:
        spool.close()


@router.get("/cases/{case_id}/export")
def export(
    case_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    case = cases.get(db, user.clinic_id, case_id)
    files = db.execute("SELECT * FROM files WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()
    spool = _zip(db, case, files)
    with db:
        audit.record(db, user.clinic_id, user.id, "export", case_id)
    return StreamingResponse(
        _stream(spool),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="case-{case_id}-export.zip"'},
    )


def _counts(db: sqlite3.Connection, case_id: int) -> dict:
    def count(table: str) -> int:
        sql = f"SELECT COUNT(*) AS n FROM {table} WHERE case_id = ?"  # noqa: S608
        return db.execute(sql, (case_id,)).fetchone()["n"]

    return {
        "messages": count("messages"),
        "pictures": count("files"),
        "quotes": count("quotes"),
        "visits": count("visits"),
        "reminders": count("reminders"),
    }


def _delete_page(request, db, user, case, error=None, status=200):
    return page(
        request,
        "desk/delete.html",
        status_code=status,
        error=error,
        case=case,
        title=patient_label(case),
        counts=_counts(db, case["id"]),
    )


@router.get("/cases/{case_id}/delete", response_class=HTMLResponse)
def delete_page(
    request: Request,
    case_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    return _delete_page(request, db, user, cases.get(db, user.clinic_id, case_id))


@router.post("/cases/{case_id}/delete")
def delete(
    request: Request,
    case_id: int,
    confirm: str = Form("", max_length=40),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    case = cases.get(db, user.clinic_id, case_id)
    if confirm.strip() != str(case_id):
        error = "The number does not match. Type the case number exactly as shown."
        return _delete_page(request, db, user, case, error, 400)
    with db:
        begin(db)
        names = [
            row["stored_name"]
            for row in db.execute("SELECT stored_name FROM files WHERE case_id = ?", (case_id,))
        ]
        plan.forget_case(db, case_id)
        db.execute("DELETE FROM cases WHERE id = ? AND clinic_id = ?", (case_id, user.clinic_id))
        audit.record(db, user.clinic_id, user.id, "delete", case_id)
    storage.remove(names)  # only after the rows are gone and committed
    return RedirectResponse("/?done=deleted", status_code=303)


def _months_ago(moment: datetime, months: int) -> datetime:
    total = moment.year * 12 + moment.month - 1 - months
    year, month = divmod(total, 12)
    month += 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def past_retention(db: sqlite3.Connection, clinic_id: int) -> list[dict]:
    """Cases whose last message, last visit and last action by a person are all older than the
    clinic's retention time. Nothing is deleted by itself: the list only points to the pages."""
    months = cases.clinic(db, clinic_id)["retention_months"]
    cutoff = _months_ago(config.now(), months)
    found = []
    for row in db.execute(
        """SELECT c.id, c.name, c.phone, c.created_at,
           (SELECT MAX(created_at) FROM messages m WHERE m.case_id = c.id) AS last_message,
           (SELECT MAX(starts_at) FROM visits v WHERE v.case_id = c.id) AS last_visit,
           (SELECT MAX(at) FROM activity a WHERE a.case_id = c.id AND a.user_id IS NOT NULL)
             AS last_person
           FROM cases c WHERE c.clinic_id = ?""",
        (clinic_id,),
    ):
        times = [row[key] for key in ("created_at", "last_message", "last_visit", "last_person")]
        last = max(parse_time(value) for value in times if value)
        if last < cutoff:
            found.append({"id": row["id"], "name": row["name"] or f"+{row['phone']}", "last": last})
    found.sort(key=lambda item: item["last"])
    return found
