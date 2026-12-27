"""Helpers for the tests of the patient side. `db` is a quick stand-in for the shared fixture: the
made-up clinics are built once per test file and copied, instead of hashed again for every test."""

import shutil

import pytest

from conftest import user
from dentdesk import config, demo, outbox
from dentdesk.db import connect
from dentdesk.patient import webhook_routes as hook

TIRANA, DURRES = "100000000001", "100000000002"
PHONE = "390000000001"


def say(db, text, phone=PHONE, number=TIRANA):
    return hook.process(db, hook.payload_for(number, hook.text_message(phone, text)))


def case_of(db, phone=PHONE, number=TIRANA):
    return db.execute(
        """SELECT c.* FROM cases c JOIN clinics k ON k.id = c.clinic_id
           WHERE c.phone = ? AND k.wa_number_id = ?""",
        (phone, number),
    ).fetchone()


def delivered(db):
    return [row["text"] for row in db.execute("SELECT text FROM deliveries ORDER BY id")]


def drafts(db):
    rows = db.execute(
        """SELECT id, text, note FROM messages WHERE direction = 'out' AND status = 'draft'
           AND kind = 'chat' ORDER BY id"""
    ).fetchall()
    return rows


def last_draft(db):
    rows = drafts(db)
    assert rows, "no draft is waiting"
    return rows[-1]


def approve(db, text=None, username="desk.tirana", phone=PHONE):
    """A person at the desk approves the waiting draft, as the board would."""
    case = case_of(db, phone)
    draft = last_draft(db)
    with db:
        outbox.approve_and_send(db, user(db, username), case["id"], draft["id"], text)


def only_price_answers_went_out(db):
    kinds = db.execute(
        "SELECT m.kind FROM deliveries d JOIN messages m ON m.id = d.message_id"
    ).fetchall()
    return all(row["kind"] == "price" for row in kinds)


def agree(db, phone=PHONE):
    """The patient has been asked, a person sent it, and the patient said yes."""
    say(db, "Buongiorno", phone)
    approve(db, phone=phone)
    say(db, "Sì", phone)


@pytest.fixture(scope="module")
def template_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("template") / "template.db"
    conn = connect(path)
    demo.fill(conn)
    conn.close()
    return path


@pytest.fixture(name="db")
def fast_db(template_db):
    shutil.copy(template_db, config.db_path())
    conn = connect()
    yield conn
    conn.close()
