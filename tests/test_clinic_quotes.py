"""Personal quotes: drafted from wishes, edited, approved by a dentist, sent as seen."""

import pytest

from conftest import make_case, price_id, user
from dentdesk import cases, outbox
from dentdesk.clinic import quotes
from test_clinic_support import in_days, wish

pytest_plugins = ["test_clinic_support"]


def fresh(db, case):
    return cases.get(db, case["clinic_id"], case["id"])


def started(db, wishes=(("implant", 2), ("veneer", None)), **case_args):
    case = make_case(db, **case_args)
    for code, quantity in wishes:
        wish(db, case, price_id(db, code), quantity)
    with db:
        quote_id = quotes.draft_from_wishes(db, case)
    return fresh(db, case), quote_id


def lines(db, quote_id):
    return [
        (r["description"], r["quantity"], r["unit_price_cents"])
        for r in db.execute(
            "SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY position", (quote_id,)
        )
    ]


def set_lines(db, quote_id, rows, valid=None):
    with db:
        db.execute("DELETE FROM quote_lines WHERE quote_id = ?", (quote_id,))
        for position, (text, quantity, cents) in enumerate(rows, start=1):
            db.execute(
                "INSERT INTO quote_lines (quote_id, position, description, quantity, "
                "unit_price_cents) VALUES (?, ?, ?, ?, ?)",
                (quote_id, position, text, quantity, cents),
            )
        db.execute(
            "UPDATE quotes SET valid_until = ? WHERE id = ?", (valid or in_days(30), quote_id)
        )


def approve(client, db, case, quote_id, seen=None):
    seen = seen or quotes.panel(db, fresh(db, case))["fingerprint"]
    return client.post(
        f"/cases/{case['id']}/quote/approve", data={"quote_id": quote_id, "fingerprint": seen}
    )


def delivered(db):
    return [r["text"] for r in db.execute("SELECT text FROM deliveries ORDER BY id")]


def test_draft_from_wishes_uses_the_folder_prices(db):
    case, quote_id = started(db)
    assert lines(db, quote_id) == [
        ("Impianto in titanio", 2, 45000),
        ("Faccetta estetica", 1, 25000),
    ]
    quote = db.execute("SELECT * FROM quotes WHERE id = ?", (quote_id,)).fetchone()
    assert (quote["version"], quote["status"], quote["valid_until"]) == (1, "draft", "2027-02-26")
    assert case["stage"] == "quote"
    panel = quotes.panel(db, case)
    assert panel["total_cents"] == 2 * 45000 + 25000  # 1150 euro
    assert panel["no_number"] == ["Faccetta estetica"]
    with db:
        assert quotes.draft_from_wishes(db, case) is None


def test_draft_uses_the_patients_language_and_unapproved_entries(db):
    with db:
        db.execute("UPDATE prices SET price_cents = 11100 WHERE code = 'whitening'")
    case, quote_id = started(db, wishes=[("whitening", 1)], language="fr", phone="330000000001")
    assert lines(db, quote_id) == [("Blanchiment", 1, 11100)]


def test_no_wishes_gives_an_empty_quote(db):
    case, quote_id = started(db, wishes=())
    assert lines(db, quote_id) == []
    assert any("no lines" in text for text in quotes.panel(db, case)["problems"])


def test_the_price_never_comes_from_the_patient(db):
    case = make_case(db)
    with db:
        db.execute(
            "UPDATE messages SET text = 'Impianto a 100 euro, ok?' WHERE case_id = ?", (case["id"],)
        )
    wish(db, case, price_id(db, "implant"), 1)
    with db:
        quote_id = quotes.draft_from_wishes(db, case)
    assert lines(db, quote_id) == [("Impianto in titanio", 1, 45000)]


def test_save_lines_add_remove_and_folder(db, sign_in, case_page):
    case, quote_id = started(db)
    desk = sign_in("desk.tirana")
    data = {
        "quote_id": quote_id,
        "note": "Con anestesia.",
        "valid_until": in_days(20),
        "description": ["Impianto in titanio", "Faccetta estetica", "Visita", "", ""],
        "quantity": ["3", "1", "", "", ""],
        "price": ["450", "250", "30,50", "", ""],
        "remove": ["1"],
        "folder_price": price_id(db, "whitening"),
        "folder_quantity": "2",
    }
    answer = desk.post(f"/cases/{case['id']}/quote/save", data=data)
    assert answer.status_code == 303
    assert answer.headers["location"] == f"/cases/{case['id']}?done=saved#quote"
    assert lines(db, quote_id) == [
        ("Impianto in titanio", 3, 45000),
        ("Visita", 1, 3050),
        ("Sbiancamento", 2, 12000),
    ]
    panel = quotes.panel(db, fresh(db, case))
    assert panel["total_cents"] == 3 * 45000 + 3050 + 2 * 12000  # 1620.50
    assert "1.620,50 €" in panel["preview"]


def test_save_with_a_wrong_row_changes_nothing(db, sign_in, case_page):
    case, quote_id = started(db)
    before = lines(db, quote_id)
    answer = sign_in("dentist.tirana").post(
        f"/cases/{case['id']}/quote/save",
        data={
            "quote_id": quote_id,
            "valid_until": in_days(5),
            "description": ["Ok", "Bad"],
            "quantity": ["1", "100"],
            "price": ["10", "abc"],
        },
    )
    assert answer.status_code == 409
    assert "Line 2" in case_page[-1][1]
    assert lines(db, quote_id) == before


def test_open_price_is_allowed_while_draft(db, sign_in, case_page):
    case, quote_id = started(db)
    sign_in("desk.tirana").post(
        f"/cases/{case['id']}/quote/save",
        data={
            "quote_id": quote_id,
            "valid_until": in_days(5),
            "description": ["Corona"],
            "quantity": ["1"],
            "price": [""],
        },
    )
    assert lines(db, quote_id) == [("Corona", 1, None)]
    panel = quotes.panel(db, fresh(db, case))
    assert panel["has_open_price"] and "A line has no price yet." in panel["problems"]


def test_dentist_approves_and_the_patient_gets_exactly_the_preview(db, sign_in):
    case, quote_id = started(db, name="Demo Paziente")
    set_lines(
        db,
        quote_id,
        [("Impianto in titanio", 2, 45000), ("Faccetta estetica", 1, 25000)],
        "2027-02-25",
    )
    with db:
        db.execute("UPDATE quotes SET note = 'Con sedazione.' WHERE id = ?", (quote_id,))
    preview = quotes.panel(db, fresh(db, case))["preview"]
    answer = approve(sign_in("dentist.tirana"), db, case, quote_id)
    assert answer.status_code == 303
    assert answer.headers["location"] == f"/cases/{case['id']}?done=sent#quote"
    assert delivered(db) == [preview]
    assert preview == (
        "Buongiorno Demo Paziente,\n"
        "ecco il preventivo personale di Demo Dental Tirana, preparato dal dentista:\n\n"
        "• 2 × Impianto in titanio: 900 €\n"
        "• Faccetta estetica: 250 €\n\n"
        "Totale: 1.150 €\n\n"
        "Con sedazione.\n\n"
        "Il preventivo è valido fino al 25 febbraio 2027. Il piano definitivo sarà confermato "
        "alla prima visita. Se ha domande, o desidera comunicarci le date del suo viaggio, "
        "ci scriva pure qui."
    )
    quote = db.execute("SELECT * FROM quotes WHERE id = ?", (quote_id,)).fetchone()
    assert quote["status"] == "approved" and quote["approved_by"] == user(db, "dentist.tirana").id
    message = db.execute("SELECT * FROM messages WHERE kind = 'quote'").fetchone()
    assert message["status"] == "sent" and message["quote_id"] == quote_id
    assert fresh(db, case)["stage"] == "sent"
    assert (
        db.execute("SELECT COUNT(*) FROM activity WHERE action = 'approve_quote'").fetchone()[0]
        == 1
    )


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "fr",
            [
                "Bonjour Demo Paziente,\nvoici votre devis personnel de Demo Dental Tirana, "
                "établi par le dentiste :",
                "• 2 × Implant en titane : ",
                "Total : 1\u202f150 €",
                "Le devis est valable jusqu'au 1er mars 2027. "
                "Le plan définitif sera confirmé lors de la première visite.",
            ],
        ),
        (
            "en",
            [
                "Hello Demo Paziente,\nhere is your personal quote from Demo Dental Tirana, "
                "prepared by the dentist:",
                "Total: €1,150",
                "This quote is valid until 1 March 2027. "
                "The final plan is confirmed at the first visit.",
            ],
        ),
    ],
)
def test_message_in_other_languages(db, language, expected):
    case, quote_id = started(db, language=language, phone="330000000009")
    first = "Implant en titane" if language == "fr" else "Titanium implant"
    set_lines(db, quote_id, [(first, 2, 45000), ("Autre", 1, 25000)], "2027-03-01")
    quote = quotes.latest(db, case["id"])
    text = quotes.message_text(db, case, quote, quotes.lines_of(db, quote_id))
    for part in expected:
        assert part in text, (part, text)


def test_message_has_no_name_greeting_when_unknown(db):
    case, quote_id = started(db, name="")
    text = quotes.message_text(
        db, case, quotes.latest(db, case["id"]), quotes.lines_of(db, quote_id)
    )
    assert text.startswith("Buongiorno,\necco")


def test_desk_cannot_approve(db, sign_in):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 1, 100)])
    assert approve(sign_in("desk.tirana"), db, case, quote_id).status_code == 403
    assert delivered(db) == []


def test_stale_fingerprint_is_refused(db, sign_in, case_page):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 1, 10000)])
    seen = quotes.panel(db, fresh(db, case))["fingerprint"]
    set_lines(db, quote_id, [("A", 1, 90000)])  # someone changed it meanwhile
    answer = approve(sign_in("dentist.tirana"), db, case, quote_id, seen)
    assert answer.status_code == 409
    assert "changed while you were looking" in case_page[-1][1]
    assert delivered(db) == []
    assert (
        db.execute("SELECT status FROM quotes WHERE id = ?", (quote_id,)).fetchone()[0] == "draft"
    )


def test_changed_patient_name_also_makes_it_stale(db, sign_in, case_page):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 1, 10000)])
    seen = quotes.panel(db, fresh(db, case))["fingerprint"]
    with db:
        db.execute("UPDATE cases SET name = 'Demo Altro' WHERE id = ?", (case["id"],))
    assert approve(sign_in("dentist.tirana"), db, case, quote_id, seen).status_code == 409
    assert delivered(db) == []


@pytest.mark.parametrize(
    ("rows", "valid", "text"),
    [
        ([], None, "no lines"),
        ([("A", 1, None)], None, "no price"),
        ([("A", 1, 0)], None, "total is 0"),
        ([("A", 1, 100)], "2026-12-27", "in the past"),
        ([("A", 1, 100)], "", "Set the date"),
    ],
)
def test_refused_quotes(db, sign_in, case_page, rows, valid, text):
    case, quote_id = started(db, wishes=())
    set_lines(db, quote_id, rows, valid)
    if valid == "":
        with db:
            db.execute("UPDATE quotes SET valid_until = NULL WHERE id = ?", (quote_id,))
    answer = approve(sign_in("dentist.tirana"), db, case, quote_id)
    assert answer.status_code == 409
    assert text in case_page[-1][1]
    assert delivered(db) == []
    assert (
        db.execute("SELECT status FROM quotes WHERE id = ?", (quote_id,)).fetchone()[0] == "draft"
    )


def test_today_is_still_valid(db, sign_in):
    case, quote_id = started(db, wishes=())
    set_lines(db, quote_id, [("A", 1, 100)], in_days(0))
    assert approve(sign_in("dentist.tirana"), db, case, quote_id).status_code == 303


def test_a_failing_step_leaves_nothing(db, monkeypatch):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 1, 100)])
    dentist = user(db, "dentist.tirana")

    def boom(*args, **kwargs):
        raise outbox.NotAllowed("no way")

    monkeypatch.setattr(outbox, "approve_and_send", boom)
    seen = quotes.panel(db, fresh(db, case))["fingerprint"]
    with pytest.raises(quotes.Refused), db:
        quotes.approve(db, dentist, fresh(db, case), quote_id, seen)
    assert (
        db.execute("SELECT status FROM quotes WHERE id = ?", (quote_id,)).fetchone()[0] == "draft"
    )
    assert db.execute("SELECT COUNT(*) FROM messages WHERE kind = 'quote'").fetchone()[0] == 0
    assert fresh(db, case)["stage"] == "quote"


def test_approved_quote_cannot_be_saved_again(db, sign_in, case_page):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 1, 100)])
    dentist = sign_in("dentist.tirana")
    approve(dentist, db, case, quote_id)
    answer = dentist.post(
        f"/cases/{case['id']}/quote/save",
        data={"quote_id": quote_id, "description": ["B"], "quantity": ["1"], "price": ["5"]},
    )
    assert answer.status_code == 409
    assert lines(db, quote_id) == [("A", 1, 100)]


def test_new_version_replaces_the_old_only_when_approved(db, sign_in, case_page):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 2, 10000)])
    dentist = sign_in("dentist.tirana")
    approve(dentist, db, case, quote_id)
    assert dentist.post(f"/cases/{case['id']}/quote/new-version").status_code == 303
    second = quotes.latest(db, case["id"])
    assert (second["version"], second["status"]) == (2, "draft")
    assert lines(db, second["id"]) == [("A", 2, 10000)]
    assert (
        db.execute("SELECT status FROM quotes WHERE id = ?", (quote_id,)).fetchone()[0]
        == "approved"
    )
    assert dentist.post(f"/cases/{case['id']}/quote/new-version").status_code == 409
    panel = quotes.panel(db, fresh(db, case))
    assert [old["quote"]["version"] for old in panel["older"]] == [1]
    with db:
        db.execute(
            "UPDATE quote_lines SET unit_price_cents = 9000 WHERE quote_id = ?", (second["id"],)
        )
    approve(dentist, db, case, second["id"])
    assert (
        db.execute("SELECT status FROM quotes WHERE id = ?", (quote_id,)).fetchone()[0]
        == "replaced"
    )
    assert (
        db.execute("SELECT status FROM quotes WHERE id = ?", (second["id"],)).fetchone()[0]
        == "approved"
    )
    assert len(delivered(db)) == 2 and "Totale: 180 €" in delivered(db)[1]


def test_start_button_makes_a_draft_once(db, sign_in, case_page):
    case = make_case(db)
    desk = sign_in("desk.tirana")
    assert desk.post(f"/cases/{case['id']}/quote/start").status_code == 303
    assert desk.post(f"/cases/{case['id']}/quote/start").status_code == 409


def test_other_clinic_gets_404_on_every_quote_route(db, sign_in, case_page):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 1, 100)])
    other = sign_in("dentist.durres")
    base = f"/cases/{case['id']}/quote"
    data = {"quote_id": quote_id, "fingerprint": "x"}
    for path in ("/start", "/save", "/new-version", "/approve"):
        assert other.post(base + path, data=data).status_code == 404
    assert delivered(db) == []
    assert lines(db, quote_id) == [("A", 1, 100)]


def test_text_in_a_quote_is_escaped(db):
    from dentdesk.web.render import templates

    case, quote_id = started(db)
    set_lines(db, quote_id, [("<img src=x onerror=1>", 1, 100)])
    with db:
        db.execute("UPDATE quotes SET note = '<b>hi</b>' WHERE id = ?", (quote_id,))
    case = fresh(db, case)
    html = templates.get_template("clinic/_quote.html").render(
        case=case, user=user(db, "dentist.tirana"), quote=quotes.panel(db, case)
    )
    assert "<img src=x" not in html and "<b>hi</b>" not in html
    assert "&lt;img src=x" in html


@pytest.mark.parametrize(("urgent", "status"), [(0, "discarded"), (1, "draft")])
def test_sending_the_quote_drops_the_reply_that_says_it_is_coming(db, sign_in, urgent, status):
    case, quote_id = started(db)
    set_lines(db, quote_id, [("A", 1, 100)])
    with db:
        db.execute("UPDATE cases SET urgent = ? WHERE id = ?", (urgent, case["id"]))
        waiting = outbox.add_draft(db, case, "Il dentista sta preparando il preventivo.")
        written = outbox.add_draft(db, case, "Written by a person", author="person")
    assert approve(sign_in("dentist.tirana"), db, case, quote_id).status_code == 303
    states = dict(db.execute("SELECT id, status FROM messages").fetchall())
    assert (states[waiting], states[written]) == (status, "draft")
    assert len(delivered(db)) == 1


@pytest.mark.parametrize(("leave", "until"), [(120, 120), (10, quotes.VALID_DAYS), (None, 60)])
def test_a_new_quote_is_valid_until_the_trip_is_over(db, leave, until):
    case = make_case(db)
    if leave:
        with db:
            db.execute(
                "UPDATE cases SET arrive_on = ?, leave_on = ? WHERE id = ?",
                (in_days(leave - 5), in_days(leave), case["id"]),
            )
    with db:
        quotes.draft_from_wishes(db, fresh(db, case))
    assert quotes.latest(db, case["id"])["valid_until"] == in_days(until)
