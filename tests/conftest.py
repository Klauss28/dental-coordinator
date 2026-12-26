import sqlite3

import pytest
from fastapi.testclient import TestClient

from dentdesk import auth, cases, config, demo
from dentdesk.app import create_app
from dentdesk.db import connect

# The smallest real PNG and a tiny JPEG shell: enough for the check by content.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"
)
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch, tmp_path):
    """Every test: its own database and files, a fixed day, no settings from the real machine."""
    for name in (
        "DENTDESK_BASE_URL",
        "DENTDESK_HOSTS",
        "DENTDESK_MEDIA",
        "DENTDESK_SIMULATOR",
        "WHATSAPP_VERIFY_TOKEN",
        "WHATSAPP_APP_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DENTDESK_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("DENTDESK_FILES", str(tmp_path / "files"))
    monkeypatch.setenv("DENTDESK_TODAY", "2026-12-28")
    monkeypatch.setitem(auth._SCRYPT, "n", 2**4)  # cheap passwords keep the suite quick


@pytest.fixture
def db():
    """A database with the two made-up clinics, their approved price folders, and no patients."""
    conn = connect()
    demo.fill(conn)
    yield conn
    conn.close()


@pytest.fixture
def app(db):
    return create_app()


@pytest.fixture
def visitor(app):
    """A browser without a sign-in. Sends the Origin header that changing requests need."""
    with TestClient(
        app,
        base_url="http://localhost",
        headers={"origin": "http://localhost"},
        follow_redirects=False,
    ) as client:
        yield client


@pytest.fixture
def sign_in(app):
    """sign_in("dentist.tirana") gives a browser that is signed in as that person."""
    opened = []

    def _sign_in(username: str) -> TestClient:
        client = TestClient(
            app,
            base_url="http://localhost",
            headers={"origin": "http://localhost"},
            follow_redirects=False,
        )
        opened.append(client)
        answer = client.post("/login", data={"username": username, "password": demo.DEMO_PASSWORD})
        assert answer.status_code == 303, answer.text
        return client

    yield _sign_in
    for client in opened:
        client.close()


def clinic_id(db: sqlite3.Connection, slug: str = "demo-tirana") -> int:
    return db.execute("SELECT id FROM clinics WHERE slug = ?", (slug,)).fetchone()["id"]


def price_id(db: sqlite3.Connection, code: str, slug: str = "demo-tirana") -> int:
    return db.execute(
        "SELECT id FROM prices WHERE code = ? AND clinic_id = ?", (code, clinic_id(db, slug))
    ).fetchone()["id"]


def make_case(
    db: sqlite3.Connection,
    slug: str = "demo-tirana",
    phone: str = "390000000001",
    language: str = "it",
    name: str = "Demo Paziente",
) -> sqlite3.Row:
    """A case with one message from the patient."""
    clinic = clinic_id(db, slug)
    with db:
        case_id = cases.find_or_create(db, clinic, phone)
        db.execute(
            "UPDATE cases SET language = ?, name = ?, last_in_at = ? WHERE id = ?",
            (language, name, config.stamp(), case_id),
        )
        db.execute(
            """INSERT INTO messages (clinic_id, case_id, direction, author, text, status,
               created_at) VALUES (?, ?, 'in', 'patient', 'Buongiorno', 'received', ?)""",
            (clinic, case_id, config.stamp()),
        )
    return cases.get(db, clinic, case_id)


def user(db: sqlite3.Connection, username: str):
    """The signed-in person as the code sees them, without a browser."""
    from dentdesk.auth import User

    row = db.execute(
        """SELECT u.*, c.name AS clinic_name FROM users u JOIN clinics c ON c.id = u.clinic_id
           WHERE username = ?""",
        (username,),
    ).fetchone()
    return User(
        row["id"], row["clinic_id"], row["clinic_name"], row["username"], row["name"], row["role"]
    )
