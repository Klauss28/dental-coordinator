"""X-rays and photos. The app stores them and hands them to the desk; it never interprets them."""

import secrets
import sqlite3
from pathlib import Path

from . import config

MAX_BYTES = 10 * 1024 * 1024
MAX_FILES_PER_CASE = 40
SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png"}


class NotAPicture(Exception):
    """The text says why, for the person who sent it or for the desk."""


def media_type(data: bytes) -> str | None:
    """By content. The name and the type the sender claims are not trusted."""
    if data.startswith(b"\xff\xd8\xff") and data.rstrip(b"\x00").endswith(b"\xff\xd9"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in data[-16:]:
        return "image/png"
    return None


def save(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    data: bytes,
    source: str,
    message_id: int | None = None,
) -> int:
    """Store a picture for a case. Does not commit. Raises NotAPicture."""
    if len(data) > MAX_BYTES:
        raise NotAPicture("The picture is larger than 10 MB.")
    kind = media_type(data)
    if kind is None:
        raise NotAPicture("This is not a JPEG or PNG picture.")
    count = db.execute(
        "SELECT COUNT(*) AS n FROM files WHERE case_id = ?", (case["id"],)
    ).fetchone()["n"]
    if count >= MAX_FILES_PER_CASE:
        raise NotAPicture("This case already has the most pictures it can hold.")
    name = secrets.token_hex(16) + SUFFIX[kind]
    folder = config.files_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    target.write_bytes(data)
    try:
        cursor = db.execute(
            """INSERT INTO files (clinic_id, case_id, message_id, source, stored_name, media_type,
               size, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                case["clinic_id"],
                case["id"],
                message_id,
                source,
                name,
                kind,
                len(data),
                config.stamp(),
            ),
        )
    except sqlite3.Error:
        target.unlink(missing_ok=True)
        raise
    return cursor.lastrowid


def path_of(row: sqlite3.Row) -> Path:
    return config.files_dir() / row["stored_name"]


def remove(names: list[str]) -> None:
    """Delete pictures from the disk, after the rows are gone and committed."""
    for name in names:
        (config.files_dir() / Path(name).name).unlink(missing_ok=True)
