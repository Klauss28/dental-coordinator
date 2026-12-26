"""Helpers for the clinic tests. Import the fixture and the functions from here."""

import sqlite3
from datetime import date, datetime, timedelta

import pytest
from fastapi.responses import HTMLResponse

from dentdesk import auth, config


@pytest.fixture(autouse=True)
def cheap_passwords(monkeypatch):
    """The demo passwords are hashed with scrypt; a light setting keeps the tests quick."""
    monkeypatch.setattr(auth, "_SCRYPT", {"n": 2**4, "r": 8, "p": 1, "dklen": 32})


@pytest.fixture
def case_page(monkeypatch):
    """Stand-in for the desk part's case page: shows the problem it was given."""
    calls = []

    def show(request, db, user, case_id, error=None, status=200):
        calls.append((case_id, error, status))
        return HTMLResponse(f"CASE {case_id} ERROR {error}", status_code=status)

    monkeypatch.setattr("dentdesk.desk.case_routes.show", show, raising=False)
    return calls


def wish(db: sqlite3.Connection, case, price_id: int, quantity: int | None) -> None:
    with db:
        db.execute(
            "INSERT INTO wishes (case_id, clinic_id, price_id, quantity) VALUES (?, ?, ?, ?)",
            (case["id"], case["clinic_id"], price_id, quantity),
        )


def in_days(days: int) -> str:
    return (config.today() + timedelta(days=days)).isoformat()


def next_day(weekday: int, weeks: int = 1) -> date:
    """A day in the future that is this weekday (Monday is 0)."""
    day = config.today() + timedelta(weeks=weeks)
    return day + timedelta(days=(weekday - day.weekday()) % 7)


def stamp_of(text: str) -> datetime:
    return datetime.fromisoformat(text)
