"""Nothing reaches a patient without an approval: through the code and against the database."""

import sqlite3

import pytest

from conftest import make_case, price_id, user
from dentdesk import config, outbox
from dentdesk.outbox import NotAllowed, PriceItem


def delivered(db):
    return [row["text"] for row in db.execute("SELECT text FROM deliveries ORDER BY id")]


def add(db, case, text="Buongiorno!", **more):
    with db:
        return outbox.add_draft(db, case, text, **more)


def test_a_draft_reaches_nobody(db):
    add(db, make_case(db))
    assert delivered(db) == []


def test_an_approved_draft_goes_out_with_the_text_the_person_saw(db):
    case = make_case(db)
    draft = add(db, case)
    with db:
        outbox.approve_and_send(db, user(db, "desk.tirana"), case["id"], draft, "Salve!")
    assert delivered(db) == ["Salve!"]
    row = db.execute("SELECT * FROM messages WHERE id = ?", (draft,)).fetchone()
    assert (row["status"], row["author"]) == ("sent", "person")
    assert row["approved_by"] == user(db, "desk.tirana").id


def test_a_draft_goes_out_only_once(db):
    case = make_case(db)
    draft = add(db, case)
    with db:
        outbox.approve_and_send(db, user(db, "desk.tirana"), case["id"], draft)
    with pytest.raises(NotAllowed), db:
        outbox.approve_and_send(db, user(db, "desk.tirana"), case["id"], draft)
    assert len(delivered(db)) == 1


def test_another_clinic_cannot_approve(db):
    case = make_case(db)
    draft = add(db, case)
    with pytest.raises(Exception) as error, db:
        outbox.approve_and_send(db, user(db, "dentist.durres"), case["id"], draft)
    assert error.value.status_code == 404
    assert delivered(db) == []


def test_a_discarded_or_replaced_draft_cannot_go_out(db):
    case = make_case(db)
    person = user(db, "desk.tirana")
    first, second = add(db, case), add(db, case)
    with db:
        outbox.discard(db, person, case["id"], first)
        outbox.drop_old_replies(db, case["id"])
    for draft in (first, second):
        with pytest.raises(NotAllowed), db:
            outbox.approve_and_send(db, person, case["id"], draft)
    assert delivered(db) == []


def test_prices_go_out_by_themselves_with_the_amounts_of_the_folder(db):
    case = make_case(db)
    with db:
        outbox.send_price_answer(db, case, [PriceItem(price_id(db, "implant"), 2)])
    (text,) = delivered(db)
    assert "Impianto in titanio: 450 € a dente (2 × 450 € = 900 €)" in text
    assert "/privacy/demo-tirana?lang=it" in text


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE prices SET price_cents = 1 WHERE id = :id",
        "UPDATE prices SET words_it = 'altro' WHERE id = :id",
        "UPDATE prices SET approved_by = NULL WHERE id = :id",
        "UPDATE prices SET archived = 1 WHERE id = :id",
        "UPDATE clinics SET auto_prices = 0",
    ],
)
def test_no_price_answer_without_a_valid_approval(db, change):
    case = make_case(db)
    entry = price_id(db, "implant")
    with db:
        db.execute(change, {"id": entry} if ":id" in change else {})
    with pytest.raises(NotAllowed), db:
        outbox.send_price_answer(db, case, [PriceItem(entry)])
    assert delivered(db) == []


def test_no_price_answer_from_the_other_clinics_folder(db):
    with pytest.raises(NotAllowed), db:
        outbox.send_price_answer(
            db, make_case(db), [PriceItem(price_id(db, "implant", "demo-durres"))]
        )
    assert delivered(db) == []


# The same rules once more, against the database itself, as if the code above had a bug.


def test_the_database_refuses_a_message_that_is_born_sent(db):
    case = make_case(db)
    with pytest.raises(sqlite3.IntegrityError), db:
        db.execute(
            """INSERT INTO messages (clinic_id, case_id, direction, author, text, status,
               created_at) VALUES (?, ?, 'out', 'bot', 'x', 'sent', 'now')""",
            (case["clinic_id"], case["id"]),
        )


@pytest.mark.parametrize("kind", ["chat", "price", "visits"])
def test_the_database_refuses_sending_without_approval(db, kind):
    draft = add(db, make_case(db), kind=kind)
    with pytest.raises(sqlite3.IntegrityError), db:
        db.execute("UPDATE messages SET status = 'sent' WHERE id = ?", (draft,))


def test_the_database_refuses_an_approver_of_another_clinic(db):
    draft = add(db, make_case(db))
    with pytest.raises(sqlite3.IntegrityError), db:
        db.execute(
            "UPDATE messages SET status = 'sent', approved_by = ? WHERE id = ?",
            (user(db, "desk.durres").id, draft),
        )


def test_the_database_refuses_a_quote_without_a_dentist(db):
    case = make_case(db)
    dentist, desk = user(db, "dentist.tirana"), user(db, "desk.tirana")
    with db:
        quote = db.execute(
            """INSERT INTO quotes (clinic_id, case_id, version, created_at)
               VALUES (?, ?, 1, 'now')""",
            (case["clinic_id"], case["id"]),
        ).lastrowid
    draft = add(db, case, kind="quote", quote_id=quote)
    with pytest.raises(sqlite3.IntegrityError), db:  # the quote itself is not approved
        db.execute(
            "UPDATE messages SET status = 'sent', approved_by = ? WHERE id = ?",
            (dentist.id, draft),
        )
    with db:
        db.execute(
            "UPDATE quotes SET status = 'approved', approved_by = ? WHERE id = ?",
            (dentist.id, quote),
        )
    with pytest.raises(sqlite3.IntegrityError), db:  # the desk is not a dentist
        db.execute(
            "UPDATE messages SET status = 'sent', approved_by = ? WHERE id = ?", (desk.id, draft)
        )


def test_the_database_refuses_a_delivery_that_differs(db):
    case = make_case(db)
    draft = add(db, case)
    insert = """INSERT INTO deliveries (message_id, case_id, phone, text, sent_at)
                VALUES (?, ?, ?, ?, 'now')"""
    with pytest.raises(sqlite3.IntegrityError), db:  # still a draft
        db.execute(insert, (draft, case["id"], case["phone"], "Buongiorno!"))
    with db:
        db.execute(
            "UPDATE messages SET status = 'sent', approved_by = ?, sent_at = ? WHERE id = ?",
            (user(db, "desk.tirana").id, config.stamp(), draft),
        )
    with pytest.raises(sqlite3.IntegrityError), db:  # another text
        db.execute(insert, (draft, case["id"], case["phone"], "Other words"))
    with pytest.raises(sqlite3.IntegrityError), db:  # another phone
        db.execute(insert, (draft, case["id"], "390000000099", "Buongiorno!"))


def test_only_a_dentist_of_the_clinic_approves_prices(db):
    entry = price_id(db, "implant")
    with db:
        db.execute("UPDATE prices SET price_cents = 46000 WHERE id = ?", (entry,))
    row = db.execute("SELECT * FROM prices WHERE id = ?", (entry,)).fetchone()
    assert (row["approved_by"], row["approved_at"], row["revision"]) == (None, None, 2)
    for username in ("desk.tirana", "dentist.durres"):
        with pytest.raises(sqlite3.IntegrityError), db:
            db.execute(
                "UPDATE prices SET approved_by = ? WHERE id = ?", (user(db, username).id, entry)
            )


def test_a_text_that_is_too_long_is_refused_not_cut(db, sign_in):
    case = make_case(db)
    desk = sign_in("desk.tirana")
    seen = db.execute("SELECT MAX(id) FROM messages").fetchone()[0]
    answer = desk.post(f"/cases/{case['id']}/write", data={"text": "A" * 4001, "seen": seen})
    assert answer.status_code == 409 and "4001 characters" in answer.text
    with db:
        draft = outbox.add_draft(db, case, "B" * 4000)
    answer = desk.post(
        f"/cases/{case['id']}/drafts/{draft}",
        data={"action": "approve", "text": "B" * 4500, "seen": seen},
    )
    assert answer.status_code == 409
    assert db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 0
