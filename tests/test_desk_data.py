"""One patient's data: export, delete for good, and the list past the retention time."""

import io
import json
import zipfile

from conftest import JPEG, PNG, make_case, price_id, user
from dentdesk import audit, cases, config, outbox, storage
from test_desk_support import activity, draft, patient_writes, quick_passwords  # noqa: F401

NAME, PHONE, SECRET = "Demo Zorba Unico", "390000099999", "frase segreta unica del paziente"


def full_patient(db, name=NAME, phone=PHONE, secret=SECRET, slug="demo-tirana"):
    """A patient with something in every table that holds patient data."""
    case = make_case(db, slug=slug, phone=phone, name=name)
    who = user(db, "desk.tirana" if slug == "demo-tirana" else "desk.durres")
    patient_writes(db, case, secret)
    sent = draft(db, case, f"Risposta con {secret}", author="person")
    gone = draft(db, case, f"Scartata {secret}")
    with db:
        outbox.approve_and_send(db, who, case["id"], sent)
        outbox.discard(db, who, case["id"], gone)
        db.execute(
            "INSERT INTO wishes (case_id, clinic_id, price_id, quantity) VALUES (?, ?, ?, 2)",
            (case["id"], case["clinic_id"], price_id(db, "implant", slug)),
        )
        quote_id = db.execute(
            """INSERT INTO quotes (clinic_id, case_id, version, note, created_at)
               VALUES (?, ?, 1, ?, ?)""",
            (case["clinic_id"], case["id"], f"Nota {secret}", config.stamp()),
        ).lastrowid
        db.execute(
            """INSERT INTO quote_lines (quote_id, position, description, quantity,
               unit_price_cents) VALUES (?, 1, ?, 2, 45000)""",
            (quote_id, f"Impianto per {secret}"),
        )
        db.execute(
            """INSERT INTO visits (clinic_id, case_id, starts_at, purpose)
               VALUES (?, ?, '2027-01-10T09:00:00+01:00', 'first')""",
            (case["clinic_id"], case["id"]),
        )
        rule = db.execute(
            "SELECT id FROM aftercare_rules WHERE clinic_id = ? LIMIT 1", (case["clinic_id"],)
        ).fetchone()[0]
        db.execute(
            "INSERT INTO reminders (clinic_id, case_id, rule_id, due_on) "
            "VALUES (?, ?, ?, '2027-01-11')",
            (case["clinic_id"], case["id"], rule),
        )
        db.execute(
            """INSERT INTO upload_links (clinic_id, case_id, token_hash, created_at, expires_at)
               VALUES (?, ?, ?, ?, '2027-01-01T00:00:00+01:00')""",
            (case["clinic_id"], case["id"], f"hash-of-{phone}", config.stamp()),
        )
        storage.save(db, case, PNG, "chat")
        storage.save(db, case, JPEG, "link")
        audit.record(db, case["clinic_id"], who.id, "open_case", case["id"])
    return case


def test_export_has_everything_and_nobody_else(db, sign_in):
    other = full_patient(db, "Demo Altra Persona", "390000011111", "altro testo riservato")
    case = full_patient(db)
    answer = sign_in("desk.tirana").get(f"/cases/{case['id']}/export")
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/zip"
    assert (
        answer.headers["content-disposition"]
        == f'attachment; filename="case-{case["id"]}-export.zip"'
    )
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    assert set(archive.namelist()) == {
        "patient.json", "conversation.txt", "pictures/picture-1.png", "pictures/picture-2.jpg",
    }  # fmt: skip
    assert archive.read("pictures/picture-1.png") == PNG
    data = json.loads(archive.read("patient.json"))
    assert data["case"]["name"] == NAME and data["case"]["phone"] == PHONE
    texts = {message["text"]: message["status"] for message in data["messages"]}
    assert texts[SECRET] == "received"
    assert texts[f"Risposta con {SECRET}"] == "sent"
    assert texts[f"Scartata {SECRET}"] == "discarded"
    assert data["wishes"][0]["quantity"] == 2
    assert data["quotes"][0]["lines"][0]["description"] == f"Impianto per {SECRET}"
    assert (
        data["visits"][0]["purpose"] == "first" and data["reminders"][0]["due_on"] == "2027-01-11"
    )
    assert (
        data["upload_links"][0]["expires_at"]
        and "token_hash" not in archive.read("patient.json").decode()
    )
    assert [p["source"] for p in data["pictures"]] == ["chat", "link"]
    assert data["deliveries"] and data["activity"]
    assert all("user" not in entry for entry in data["activity"])
    conversation = archive.read("conversation.txt").decode()
    assert SECRET in conversation and "(discarded draft, never sent)" in conversation
    everything = b"".join(
        archive.read(name) for name in archive.namelist() if name.endswith((".json", ".txt"))
    )
    for secret in ("Demo Altra Persona", "390000011111", "altro testo riservato", "Demo Blerina"):
        assert secret.encode() not in everything
    assert len(activity(db, "export")) == 1
    assert other["id"] != case["id"]


def test_export_of_a_picture_missing_from_the_disk_still_works(db, sign_in):
    case = full_patient(db)
    row = db.execute("SELECT * FROM files WHERE case_id = ? ORDER BY id", (case["id"],)).fetchone()
    storage.path_of(row).unlink()
    answer = sign_in("desk.tirana").get(f"/cases/{case['id']}/export")
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    assert "pictures/picture-1.png" not in archive.namelist()
    assert json.loads(archive.read("patient.json"))["pictures"][0]["file"] is None


def all_text(db) -> str:
    """Every value of every table, as text."""
    parts = []
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for row in db.execute(f'SELECT * FROM "{table}"'):  # noqa: S608
            parts.append(" ".join(str(value) for value in tuple(row)))
    return "\n".join(parts)


def test_deleting_leaves_nothing_of_the_patient_anywhere(db, sign_in, tmp_path):
    keep = full_patient(db, "Demo Altra Persona", "390000011111", "altro testo riservato")
    case = full_patient(db)
    names = [
        row[0]
        for row in db.execute("SELECT stored_name FROM files WHERE case_id = ?", (case["id"],))
    ]
    assert all((tmp_path / "files" / name).exists() for name in names)
    browser = sign_in("desk.tirana")
    page = browser.get(f"/cases/{case['id']}/delete")
    assert page.status_code == 200
    assert "cannot be undone" in page.text and "clinical record" in page.text
    assert f"type the case number: {case['id']}" in page.text

    wrong = browser.post(f"/cases/{case['id']}/delete", data={"confirm": "12345"})
    assert wrong.status_code == 400 and "does not match" in wrong.text
    assert cases.get(db, case["clinic_id"], case["id"]) is not None

    answer = browser.post(f"/cases/{case['id']}/delete", data={"confirm": str(case["id"])})
    assert (answer.status_code, answer.headers["location"]) == (303, "/?done=deleted")

    text = all_text(db)
    for needle in (NAME, PHONE, SECRET, f"hash-of-{PHONE}", f"Impianto per {SECRET}"):
        assert needle not in text, needle
    raw = (tmp_path / "test.db").read_bytes()
    for needle in (NAME, PHONE, SECRET):
        assert needle.encode() not in raw, needle
    assert not any((tmp_path / "files" / name).exists() for name in names)
    assert len(list((tmp_path / "files").iterdir())) == 2  # the other patient's two pictures
    # The other patient is whole.
    assert "altro testo riservato" in text and cases.get(db, keep["clinic_id"], keep["id"])
    # The activity keeps only the case number, who and when.
    row = activity(db, "delete")[0]
    assert (row["case_id"], row["user_id"]) == (case["id"], user(db, "desk.tirana").id)
    assert (
        db.execute("SELECT COUNT(*) FROM activity WHERE case_id = ?", (case["id"],)).fetchone()[0]
        >= 2
    )
    for table in (
        "messages",
        "wishes",
        "quotes",
        "visits",
        "reminders",
        "files",
        "upload_links",
        "deliveries",
    ):
        left = db.execute(
            f"SELECT COUNT(*) FROM {table} WHERE case_id = ?", (case["id"],)
        ).fetchone()[0]  # noqa: S608
        assert left == 0, table
    assert browser.get(f"/cases/{case['id']}").status_code == 404
    assert "deleted" in browser.get("/?done=deleted").text.lower()


def test_a_dentist_may_delete_too_and_deleting_twice_is_a_404(db, sign_in):
    case = make_case(db)
    browser = sign_in("dentist.tirana")
    data = {"confirm": str(case["id"])}
    assert browser.post(f"/cases/{case['id']}/delete", data=data).status_code == 303
    assert browser.post(f"/cases/{case['id']}/delete", data=data).status_code == 404


def test_the_delete_page_shows_what_goes_with_html_escaped(db, sign_in):
    case = make_case(db, name="<b>Demo</b>")
    html = sign_in("desk.tirana").get(f"/cases/{case['id']}/delete").text
    assert "<b>Demo</b>" not in html and "1 message" in html


def old_case(db, phone, name, when="2023-01-01T10:00:00+01:00"):
    case = make_case(db, phone=phone, name=name)
    with db:
        db.execute(
            "UPDATE cases SET created_at = ?, last_in_at = ? WHERE id = ?", (when, when, case["id"])
        )
        db.execute("UPDATE messages SET created_at = ? WHERE case_id = ?", (when, case["id"]))
    return case


def test_the_list_past_the_retention_time(db, sign_in):
    old = old_case(db, "390000000001", "Demo Vecchio")
    recent_message = old_case(db, "390000000002", "Demo Messaggio Recente")
    with_visit = old_case(db, "390000000003", "Demo Visita Futura")
    touched = old_case(db, "390000000004", "Demo Toccato Da Una Persona")
    with db:
        db.execute("UPDATE clinics SET retention_months = 24")
        patient_writes(db, recent_message)
        db.execute(
            """INSERT INTO visits (clinic_id, case_id, starts_at, purpose)
               VALUES (?, ?, '2027-02-01T09:00:00+01:00', 'check')""",
            (with_visit["clinic_id"], with_visit["id"]),
        )
        audit.record(
            db, touched["clinic_id"], user(db, "desk.tirana").id, "open_case", touched["id"]
        )
    html = sign_in("desk.tirana").get("/settings").text
    assert "Past the retention time" in html
    assert f'href="/cases/{old["id"]}/delete"' in html and "Demo Vecchio" in html
    for name in ("Messaggio Recente", "Visita Futura", "Toccato Da Una Persona"):
        assert name not in html
    # Nothing was deleted by looking at the list.
    assert cases.get(db, old["clinic_id"], old["id"])
    # A shorter time catches more.
    with db:
        db.execute("UPDATE clinics SET retention_months = 1")
    html = sign_in("desk.tirana").get("/settings").text
    assert "Demo Messaggio Recente" not in html  # written today
    assert "Demo Visita Futura" not in html and "Demo Toccato" not in html


def test_the_other_clinics_old_cases_are_not_listed(db, sign_in):
    old_case(db, "390000000001", "Demo Vecchio Tirana")
    foreign = make_case(db, slug="demo-durres", phone="390000000009", name="Demo Vecchio Durres")
    with db:
        db.execute(
            "UPDATE cases SET created_at = '2023-01-01T10:00:00+01:00' WHERE id = ?",
            (foreign["id"],),
        )
        db.execute(
            "UPDATE messages SET created_at = '2023-01-01T10:00:00+01:00' WHERE case_id = ?",
            (foreign["id"],),
        )
    html = sign_in("desk.tirana").get("/settings").text
    assert "Demo Vecchio Tirana" in html and "Demo Vecchio Durres" not in html
