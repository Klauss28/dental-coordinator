"""Passwords, sessions and the lock after wrong passwords."""

import base64
import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException, Request

from . import audit, config

COOKIE = "dentdesk_session"
SESSION_HOURS = 12
MAX_FAILURES = 5
LOCK_MINUTES = 15
MIN_PASSWORD = 10
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


@dataclass(frozen=True)
class User:
    id: int
    clinic_id: int
    clinic_name: str
    username: str
    name: str
    role: str

    @property
    def is_dentist(self) -> bool:
        return self.role == "dentist"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "$".join(["scrypt", _b64(salt), _b64(digest)])


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def password_ok(password: str, stored: str) -> bool:
    _, salt, digest = stored.split("$")
    given = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), **_SCRYPT)
    return hmac.compare_digest(given, base64.b64decode(digest))


# Checked for unknown names too, so the answer takes equally long.
_NOBODY = hash_password(secrets.token_hex(16))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign_in(db: sqlite3.Connection, username: str, password: str) -> str | None:
    """The new session token, or None. A locked name gives None even for the right password."""
    username = username.strip()[:80]
    password = password[:200]
    now = config.now()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM login_failures WHERE username = ?", (username,)).fetchone()
        failures = row["failures"] if row else 0
        if row and row["locked_until"]:
            if datetime.fromisoformat(row["locked_until"]) > now:
                return None
            failures = 0
        user = db.execute(
            "SELECT * FROM users WHERE username = ? AND active = 1", (username,)
        ).fetchone()
        ok = password_ok(password, user["password_hash"] if user else _NOBODY)
        if not user or not ok:
            failures += 1
            # Invented names must not fill the table.
            db.execute(
                """DELETE FROM login_failures WHERE username NOT IN (SELECT username FROM users)
                   AND (SELECT COUNT(*) FROM login_failures) > 1000"""
            )
            until = (now + timedelta(minutes=LOCK_MINUTES)).isoformat()
            db.execute(
                """INSERT INTO login_failures (username, failures, locked_until) VALUES (?, ?, ?)
                   ON CONFLICT (username) DO UPDATE SET failures = excluded.failures,
                   locked_until = excluded.locked_until""",
                (username, failures, until if failures >= MAX_FAILURES else None),
            )
            return None
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM login_failures WHERE username = ?", (username,))
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now.isoformat(),))
        db.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (token_hash(token), user["id"], (now + timedelta(hours=SESSION_HOURS)).isoformat()),
        )
        audit.record(db, user["clinic_id"], user["id"], "sign_in")
    return token


def user_for(db: sqlite3.Connection, token: str | None) -> User | None:
    if not token:
        return None
    row = db.execute(
        """SELECT u.*, c.name AS clinic_name, s.expires_at FROM sessions s
           JOIN users u ON u.id = s.user_id JOIN clinics c ON c.id = u.clinic_id
           WHERE s.token_hash = ? AND u.active = 1""",
        (token_hash(token),),
    ).fetchone()
    if row is None or datetime.fromisoformat(row["expires_at"]) <= config.now():
        return None
    return User(
        row["id"], row["clinic_id"], row["clinic_name"], row["username"], row["name"], row["role"]
    )


def sign_out(db: sqlite3.Connection, token: str) -> None:
    with db:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))


def current_user(request: Request) -> User:
    """FastAPI dependency. The middleware in app.py has already turned away everybody else."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=403, detail="Not signed in.")
    return user


def dentist_only(request: Request) -> User:
    """FastAPI dependency for what only a dentist may do."""
    user = current_user(request)
    if not user.is_dentist:
        raise HTTPException(status_code=403, detail="Only a dentist can do this.")
    return user
