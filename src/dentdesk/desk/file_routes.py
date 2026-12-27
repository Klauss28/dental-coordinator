"""X-rays. The app stores them and hands them over; it never looks inside them."""

import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from .. import audit, auth, cases, storage
from ..db import get_db

router = APIRouter()
SUFFIX = {"image/jpeg": "jpg", "image/png": "png"}


def _file(db: sqlite3.Connection, user: auth.User, file_id: int) -> sqlite3.Row:
    """The picture, only when its case belongs to the signed-in person's clinic."""
    row = db.execute(
        "SELECT * FROM files WHERE id = ? AND clinic_id = ?", (file_id, user.clinic_id)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="There is no such picture.")
    cases.get(db, user.clinic_id, row["case_id"])
    return row


def picture_number(db: sqlite3.Connection, row: sqlite3.Row) -> int:
    return db.execute(
        "SELECT COUNT(*) AS n FROM files WHERE case_id = ? AND id <= ?", (row["case_id"], row["id"])
    ).fetchone()["n"]


def _send(db: sqlite3.Connection, row: sqlite3.Row) -> Response:
    path = storage.path_of(row)
    try:
        data = path.read_bytes()
    except OSError:
        raise HTTPException(
            status_code=404, detail="The picture is no longer on this computer."
        ) from None
    name = f"case-{row['case_id']}-picture-{picture_number(db, row)}.{SUFFIX[row['media_type']]}"
    return Response(
        data,
        media_type=row["media_type"],
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )


@router.get("/files/{file_id}")
def open_file(
    file_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    row = _file(db, user, file_id)
    response = _send(db, row)  # a missing file is a 404 before anything is recorded
    with db:
        audit.record(db, user.clinic_id, user.id, "open_file", row["case_id"])
    return response


@router.get("/files/{file_id}/small")
def open_thumbnail(
    file_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    """The same picture for the small view on the case page. Not recorded as opened."""
    return _send(db, _file(db, user, file_id))
