"""The whole flow through the front doors: two patients write in, the clinic does the rest."""

import re
from datetime import date, timedelta

import pytest

from dentdesk.story import CAMILLE, GIULIA, LUC, MARTA, PAOLO, Story, StoryProblem

SECRET = "a-made-up-secret"


@pytest.fixture
def story(app, monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", SECRET)
    monkeypatch.setenv("DENTDESK_BASE_URL", "http://localhost")
    told = Story(app, SECRET, say=lambda line: None)
    told.run()  # it moves DENTDESK_TODAY; the clean environment puts that back
    return told


def rows(db, sql, *args):
    return [dict(row) for row in db.execute(sql, args)]


def messages(db, phone, **wanted):
    found = rows(
        db,
        """SELECT m.* FROM messages m JOIN cases c ON c.id = m.case_id
           WHERE c.phone = ? ORDER BY m.id""",
        phone,
    )
    return [m for m in found if all(m[key] == value for key, value in wanted.items())]


def test_the_italian_patient_goes_all_the_way(story, db):
    case = story.case(GIULIA)
    quote = db.execute("SELECT * FROM quotes WHERE case_id = ?", (case,)).fetchone()
    dentist = db.execute("SELECT id FROM users WHERE username = 'dentist.tirana'").fetchone()["id"]
    assert (quote["status"], quote["approved_by"]) == ("approved", dentist)
    lines = rows(
        db, "SELECT quantity, unit_price_cents FROM quote_lines WHERE quote_id = ?", quote["id"]
    )
    assert sum(line["quantity"] * line["unit_price_cents"] for line in lines) == 134_000

    [sent] = messages(db, GIULIA, kind="quote", status="sent")
    phone = [r["text"] for r in rows(db, "SELECT text FROM deliveries WHERE phone = ?", GIULIA)]
    assert sent["text"] in phone and "1.340 €" in sent["text"]

    assert len(rows(db, "SELECT id FROM files WHERE case_id = ?", case)) == 1
    visits = rows(db, "SELECT * FROM visits WHERE case_id = ? ORDER BY starts_at", case)
    assert len(visits) == 2 and all(v["event_id"] for v in visits)
    [reminder] = messages(db, GIULIA, kind="reminder")
    assert reminder["status"] == "draft"
    assert reminder["text"] not in phone
    page = story.desk.open(f"/cases/{case}")
    assert reminder["text"][:40] in page
    story.approve(GIULIA)
    assert story.last_text(GIULIA) == reminder["text"]


def test_the_french_patient_goes_all_the_way(story, db):
    case = story.case(CAMILLE)
    assert len(rows(db, "SELECT id FROM files WHERE case_id = ?", case)) == 1
    [quote] = messages(db, CAMILLE, kind="quote", status="sent")
    assert re.search(r"660\s€", quote["text"]) and "devis" in quote["text"]
    assert (
        story.last_text(CAMILLE) == messages(db, CAMILLE, kind="visits", status="sent")[0]["text"]
    )
    assert "Demo Camille" in story.desk.open("/calendar")

    last = max(v["starts_at"] for v in rows(db, "SELECT * FROM visits WHERE case_id = ?", case))
    assert messages(db, CAMILLE, kind="reminder") == []
    story.jump_to(date.fromisoformat(last[:10]) + timedelta(days=1))
    [reminder] = messages(db, CAMILLE, kind="reminder")
    assert reminder["status"] == "draft" and reminder["text"].startswith("Bonjour")


def test_a_saved_quote_waits_for_the_dentist(story, db):
    case = story.case(MARTA)
    before = story.last_text(MARTA)
    page = story.desk.open(f"/cases/{case}")
    page = story.desk.press(page, f"/cases/{case}/quote/save", note="Un saluto")
    assert "/quote/approve" not in page  # the desk may prepare it, not approve it
    with pytest.raises(StoryProblem):
        story.desk.press(page, f"/cases/{case}/quote/approve")
    assert story.last_text(MARTA) == before
    assert messages(db, MARTA, kind="quote") == []
    page = story.dentist.open(f"/cases/{case}")
    story.dentist.press(page, f"/cases/{case}/quote/approve")
    assert "Un saluto" in story.last_text(MARTA)


def test_everything_that_went_out_had_a_yes(story, db):
    """Each message on a phone: a person approved it, or it is a price answer whose entries a
    dentist approved."""
    sent = rows(
        db,
        """SELECT d.phone, d.text AS shown, m.* FROM deliveries d
           JOIN messages m ON m.id = d.message_id""",
    )
    assert len(sent) >= 10
    for message in sent:
        assert message["status"] == "sent" and message["shown"] == message["text"]
        if message["kind"] == "price":
            entries = rows(
                db,
                """SELECT u.role FROM message_prices mp JOIN prices p ON p.id = mp.price_id
                   JOIN users u ON u.id = p.approved_by WHERE mp.message_id = ?""",
                message["id"],
            )
            assert entries and {e["role"] for e in entries} == {"dentist"}
        else:
            assert message["approved_by"] is not None
    waiting = {m["text"] for m in rows(db, "SELECT text FROM messages WHERE status = 'draft'")}
    assert waiting and not waiting & {m["shown"] for m in sent}


def test_the_clinics_do_not_see_each_other(story, db):
    durres = story._sign_in("desk.durres")
    board = durres.open("/")
    luc, others = story.case(LUC), [story.case(p) for p in (GIULIA, CAMILLE, MARTA, PAOLO)]
    assert f"/cases/{luc}" in board
    for case in others:
        assert f"/cases/{case}" not in board
        assert durres.call("GET", f"/cases/{case}")[0] == 404
    files = rows(db, "SELECT id FROM files")
    assert files
    for file in files:
        assert durres.call("GET", f"/files/{file['id']}")[0] == 404
        assert story.desk.call("GET", f"/files/{file['id']}")[0] == 200
    assert f"/cases/{luc}" not in story.desk.open("/")
    assert story.desk.call("GET", f"/cases/{luc}")[0] == 404


def test_a_question_outside_the_folder_waits_for_the_desk(story, db):
    assert story.last_text(PAOLO) == ""
    case = db.execute("SELECT * FROM cases WHERE phone = ?", (PAOLO,)).fetchone()
    assert case["needs_desk"] and "no entry" in case["desk_reason"]
