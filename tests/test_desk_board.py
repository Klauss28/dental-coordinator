"""The board: what is shown, in what order, and whose patients."""

from conftest import make_case, price_id
from dentdesk import cases
from test_desk_support import draft, patient_writes, quick_passwords  # noqa: F401


def test_cards_show_what_matters(db, sign_in):
    case = make_case(db, name="Demo Anna", language="fr")
    with db:
        db.execute(
            "INSERT INTO wishes (case_id, clinic_id, price_id, quantity) VALUES (?, ?, ?, 2)",
            (case["id"], case["clinic_id"], price_id(db, "implant")),
        )
        db.execute(
            "INSERT INTO wishes (case_id, clinic_id, price_id, quantity) VALUES (?, ?, ?, NULL)",
            (case["id"], case["clinic_id"], price_id(db, "whitening")),
        )
    make_case(db, phone="390000000002", name="")
    html = sign_in("desk.tirana").get("/").text
    assert "Demo Anna" in html and "+390000000002" in html
    assert "2 × Titanium implant, Whitening" in html
    assert "not said yet" in html
    assert "French" in html and "0 X-rays" in html
    assert "Last wrote: today" in html


def test_what_waits_is_named_and_counted(db, sign_in):
    urgent = make_case(db, phone="390000000001", name="Demo Urgente")
    needs = make_case(db, phone="390000000002", name="Demo Serve")
    reply = make_case(db, phone="390000000003", name="Demo Risposta")
    make_case(db, phone="390000000004", name="Demo Calmo")
    with db:
        cases.flag(db, urgent["id"], "strong pain", urgent=True)
        cases.flag(db, needs["id"], "asked for a discount")
    draft(db, reply, "Buongiorno")
    html = sign_in("desk.tirana").get("/").text
    assert "3 patients wait for someone." in html
    assert "Urgent" in html and "Needs you: asked for a discount" in html
    assert "Reply to approve" in html


def test_urgent_first_then_waiting_then_recent(db, sign_in):
    quiet_new = make_case(db, phone="390000000001", name="Demo Quiet New")
    waiting = make_case(db, phone="390000000002", name="Demo Waiting")
    urgent = make_case(db, phone="390000000003", name="Demo Urgent")
    with db:
        db.execute(
            "UPDATE cases SET last_in_at = '2026-12-27T10:00:00+01:00' WHERE id = ?",
            (urgent["id"],),
        )
        db.execute(
            "UPDATE cases SET last_in_at = '2026-12-27T11:00:00+01:00' WHERE id = ?",
            (waiting["id"],),
        )
        db.execute(
            "UPDATE cases SET last_in_at = '2026-12-28T11:00:00+01:00' WHERE id = ?",
            (quiet_new["id"],),
        )
        cases.flag(db, urgent["id"], "pain", urgent=True)
    draft(db, waiting)
    html = sign_in("desk.tirana").get("/").text
    column = html[html.index('id="stage-new"') : html.index('id="stage-collecting"')]
    order = [column.index(name) for name in ("Demo Urgent", "Demo Waiting", "Demo Quiet New")]
    assert order == sorted(order)


def test_only_the_last_ten_closed_cases_show(db, sign_in):
    for number in range(12):
        case = make_case(db, phone=f"3900000001{number:02d}", name=f"Demo Closed {number:02d}")
        with db:
            cases.set_stage(db, case["id"], "closed")
            db.execute(
                "UPDATE cases SET last_in_at = ? WHERE id = ?",
                (f"2026-12-{10 + number}T09:00:00+01:00", case["id"]),
            )
    browser = sign_in("desk.tirana")
    html = browser.get("/").text
    assert "Demo Closed 11" in html and "Demo Closed 02" in html
    assert "Demo Closed 01" not in html
    assert "Show all 12 closed" in html
    assert "Demo Closed 00" in browser.get("/?closed=all").text


def test_search_by_name_or_phone_stays_in_the_clinic(db, sign_in):
    make_case(db, phone="390000000001", name="Demo Rossi")
    make_case(db, phone="390000000002", name="Demo Bianchi")
    make_case(db, slug="demo-durres", phone="390000000009", name="Demo Rossi Altrove")
    browser = sign_in("desk.tirana")
    found = browser.get("/?q=rossi").text
    assert "Demo Rossi" in found and "Demo Bianchi" not in found and "Altrove" not in found
    assert "1 patient matches" in found
    assert "Demo Bianchi" in browser.get("/?q=0002").text
    assert "Demo Rossi" not in browser.get("/?q=%25").text  # a wildcard is just a character


def test_the_other_clinic_sees_none_of_it(db, sign_in):
    make_case(db, name="Demo Solo Tirana")
    assert "Demo Solo Tirana" not in sign_in("desk.durres").get("/").text


def test_html_in_names_and_reasons_is_escaped(db, sign_in):
    case = make_case(db, name="<script>alert(1)</script>")
    with db:
        cases.flag(db, case["id"], "<b>bold</b>")
    html = sign_in("desk.tirana").get("/").text
    assert "<script>alert(1)" not in html and "<b>bold</b>" not in html
    assert "&lt;script&gt;" in html


def test_a_new_message_moves_nothing_it_should_not(db, sign_in):
    case = make_case(db)
    patient_writes(db, case)
    assert "Nobody is waiting for you." in sign_in("desk.tirana").get("/").text
