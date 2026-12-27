"""Sign-in, the guard in front of every page, and the small shared helpers."""

import ast
from pathlib import Path

import pytest

import dentdesk
from conftest import JPEG, PNG, make_case
from dentdesk import auth, cases, demo, storage
from dentdesk.db import connect
from dentdesk.money import format_eur, parse_eur


def test_nothing_opens_without_signing_in(visitor):
    for path in ("/", "/cases/1", "/prices", "/files/1", "/anything"):
        answer = visitor.get(path)
        assert (answer.status_code, answer.headers["location"]) == (303, "/login"), path


def test_sign_in_and_out(sign_in):
    browser = sign_in("desk.tirana")
    assert "Demo Dental Tirana" in browser.get("/").text
    cookie = browser.cookies.get(auth.COOKIE)
    assert browser.post("/logout").status_code == 303
    browser.cookies.set(auth.COOKIE, cookie)
    assert browser.get("/").status_code == 303


def test_the_cookie_is_closed_to_scripts_and_other_sites(visitor):
    answer = visitor.post(
        "/login", data={"username": "desk.tirana", "password": demo.DEMO_PASSWORD}
    )
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_five_wrong_passwords_lock_the_name_for_a_while(visitor, monkeypatch):
    form = {"username": "desk.tirana", "password": "wrong"}
    for _ in range(5):
        assert visitor.post("/login", data=form).status_code == 401
    right = form | {"password": demo.DEMO_PASSWORD}
    assert visitor.post("/login", data=right).status_code == 401
    monkeypatch.setenv("DENTDESK_TODAY", "2026-12-29")
    assert visitor.post("/login", data=right).status_code == 303


def test_a_session_ends(sign_in, monkeypatch):
    browser = sign_in("desk.tirana")
    monkeypatch.setenv("DENTDESK_TODAY", "2026-12-30")
    assert browser.get("/").status_code == 303


def test_foreign_host_and_origin_are_refused(visitor):
    assert visitor.get("/login", headers={"host": "evil.example"}).status_code == 403
    for origin in ("http://evil.example", "null", ""):
        assert visitor.post("/login", headers={"origin": origin}, data={}).status_code == 403


def test_pages_are_not_kept_by_the_browser(sign_in):
    headers = sign_in("desk.tirana").get("/").headers
    assert headers["cache-control"] == "no-store"
    assert "default-src 'none'" in headers["content-security-policy"]


def test_the_package_has_no_way_to_call_outside():
    """No HTTP client and no sockets anywhere in the package."""
    banned = {
        "httpx",
        "requests",
        "urllib.request",
        "http.client",
        "socket",
        "anthropic",
        "aiohttp",
        "urllib3",
        "smtplib",
        "ftplib",
        "imaplib",
        "poplib",
        "xmlrpc.client",
        "importlib",
        "subprocess",
    }
    for path in Path(dentdesk.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
            assert not banned & set(names), f"{path.name} imports {names}"
            called = node.attr if isinstance(node, ast.Attribute) else ""
            assert called not in {"open_connection", "create_connection"}, path.name


def test_pictures_are_recognised_by_content(db):
    case = make_case(db)
    with db:
        for data in (PNG, JPEG):
            storage.save(db, case, data, "chat")
    for bad in (b"<svg onload=alert(1)>", b"%PDF-1.7", b"", PNG[:20], b"GIF89a" + PNG):
        with pytest.raises(storage.NotAPicture), db:
            storage.save(db, case, bad, "chat")
    with pytest.raises(storage.NotAPicture), db:
        storage.save(db, case, PNG[:-12] + b"\0" * storage.MAX_BYTES + PNG[-12:], "chat")
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("450", 45000),
        ("450,50", 45050),
        ("450.5", 45050),
        ("1.200", 120000),
        ("1,200.00", 120000),
        ("€ 3 900", 390000),
        ("", None),
        ("abc", None),
        ("-5", None),
        ("1.2.3", None),
        ("99999999", None),
        ("0.500", None),
        ("0.001", None),
        ("0,50", 50),
        ("²", None),
    ],
)
def test_reading_amounts(text, cents):
    assert parse_eur(text) == cents


def test_writing_amounts():
    assert [format_eur(120050, language) for language in ("it", "fr", "en")] == [
        "1.200,50 €",
        "1\u202f200,50 €",
        "€1,200.50",
    ]


def test_invented_names_do_not_fill_the_sign_in_table(db):
    with db:
        db.executemany(
            "INSERT INTO login_failures (username, failures) VALUES (?, 1)",
            [(f"nobody-{n}",) for n in range(1001)],
        )
    for _ in range(5):
        auth.sign_in(db, "dentist.tirana", "wrong")
    assert db.execute("SELECT COUNT(*) FROM login_failures").fetchone()[0] < 10
    assert auth.sign_in(db, "dentist.tirana", demo.DEMO_PASSWORD) is None  # still locked


def test_a_database_of_the_first_version_gets_the_new_column(tmp_path):
    path = tmp_path / "old.db"
    old = connect(path)
    demo.fill(old)
    case = make_case(old)
    old.execute("ALTER TABLE cases DROP COLUMN asked_before")
    old.execute("PRAGMA user_version = 1")
    old.commit()
    old.close()
    for _ in range(2):
        db = connect(path)
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        with db:
            cases.remove_consent(db, case["id"])
        newest = db.execute("SELECT MAX(id) FROM messages").fetchone()[0]
        assert db.execute("SELECT asked_before FROM cases").fetchone()[0] == newest
        db.close()
