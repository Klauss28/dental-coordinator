"""Settings and the activity list: who may change what, and what is shown."""

import pytest

from conftest import make_case, user
from dentdesk import audit
from test_desk_support import activity

GOOD = {
    "auto_prices": "on",
    "xray_by": "link",
    "email": "new@example.test",
    "retention_months": "36",
}


def clinic(db, slug="demo-tirana"):
    return db.execute("SELECT * FROM clinics WHERE slug = ?", (slug,)).fetchone()


def first_rule(db, slug="demo-tirana"):
    return db.execute(
        "SELECT * FROM aftercare_rules WHERE clinic_id = ? ORDER BY days_after",
        (clinic(db, slug)["id"],),
    ).fetchone()


def test_the_desk_reads_the_settings_but_cannot_change_them(db, sign_in):
    browser = sign_in("desk.tirana")
    html = browser.get("/settings").text
    assert "Only a dentist can change the settings" in html
    assert '<form method="post" action="/settings"' not in html
    assert "WhatsApp must not be used to pass on health data" in html
    for path in ("/settings", "/settings/aftercare"):
        assert browser.post(path, data=GOOD).status_code == 403
    rule = first_rule(db)
    answer = browser.post(f"/settings/aftercare/{rule['id']}", data={"action": "switch"})
    assert answer.status_code == 403 and first_rule(db)["active"] == 1
    assert clinic(db)["retention_months"] == 24


def test_the_dentist_changes_the_settings(db, sign_in):
    browser = sign_in("dentist.tirana")
    html = browser.get("/settings").text
    assert "private link" in html and "the safer choice" in html
    assert browser.post("/settings", data=GOOD | {"xray_by": "chat"}).status_code == 303
    row = clinic(db)
    assert (row["xray_by"], row["email"], row["retention_months"], row["auto_prices"]) == (
        "chat", "new@example.test", 36, 1,
    )  # fmt: skip
    browser.post("/settings", data={k: v for k, v in GOOD.items() if k != "auto_prices"})
    assert clinic(db)["auto_prices"] == 0
    assert len(activity(db, "settings")) == 2
    assert clinic(db, "demo-durres")["retention_months"] == 24  # the other clinic is untouched


@pytest.mark.parametrize(
    "change",
    [
        {"xray_by": "post"},
        {"email": "not an email"},
        {"email": ""},
        {"retention_months": "²"},
        {"retention_months": "0"},
        {"retention_months": "241"},
        {"retention_months": "x"},
    ],
)
def test_bad_settings_are_refused_and_what_was_typed_stays(db, sign_in, change):
    answer = sign_in("dentist.tirana").post(
        "/settings", data=GOOD | change | {"email": change.get("email", "typed@example.test")}
    )
    assert answer.status_code == 400
    assert clinic(db)["retention_months"] == 24 and clinic(db)["email"] != "new@example.test"
    assert 'role="alert"' in answer.text


def test_aftercare_rules_can_be_added_changed_switched_off_and_deleted(db, sign_in):
    browser = sign_in("dentist.tirana")
    texts = {"text_it": "Ciao", "text_fr": "Salut", "text_en": "Hi"}
    assert (
        browser.post("/settings/aftercare", data={"days_after": "30", **texts}).status_code == 303
    )
    new = db.execute("SELECT * FROM aftercare_rules WHERE days_after = 30").fetchone()
    assert new["text_fr"] == "Salut"
    url = f"/settings/aftercare/{new['id']}"
    browser.post(url, data={"action": "save", "days_after": "31", **texts, "text_en": "Hello"})
    assert db.execute(
        "SELECT days_after, text_en FROM aftercare_rules WHERE id = ?", (new["id"],)
    ).fetchone()[:] == (31, "Hello")
    browser.post(url, data={"action": "switch"})
    assert (
        db.execute("SELECT active FROM aftercare_rules WHERE id = ?", (new["id"],)).fetchone()[0]
        == 0
    )
    assert "Switched off" in browser.get("/settings").text
    assert browser.post(url, data={"action": "delete"}).status_code == 303
    assert db.execute("SELECT 1 FROM aftercare_rules WHERE id = ?", (new["id"],)).fetchone() is None


def test_a_rule_that_was_used_cannot_be_deleted(db, sign_in):
    case = make_case(db)
    rule = first_rule(db)
    with db:
        db.execute(
            "INSERT INTO reminders (clinic_id, case_id, rule_id, due_on) "
            "VALUES (?, ?, ?, '2027-01-01')",
            (case["clinic_id"], case["id"], rule["id"]),
        )
    browser = sign_in("dentist.tirana")
    assert "Already used for a reminder" in browser.get("/settings").text
    answer = browser.post(f"/settings/aftercare/{rule['id']}", data={"action": "delete"})
    assert answer.status_code == 409 and "Switch it off instead" in answer.text
    assert (
        browser.post(f"/settings/aftercare/{rule['id']}", data={"action": "switch"}).status_code
        == 303
    )


def test_a_bad_rule_is_refused_with_the_text_kept(db, sign_in):
    browser = sign_in("dentist.tirana")
    answer = browser.post(
        "/settings/aftercare",
        data={"days_after": "0", "text_it": "Uno <b>", "text_fr": "", "text_en": ""},
    )
    assert (
        answer.status_code == 400 and "1 to 730" in answer.text and "Uno &lt;b&gt;" in answer.text
    )
    answer = browser.post(
        "/settings/aftercare",
        data={"days_after": "5", "text_it": "a", "text_fr": "", "text_en": "c"},
    )
    assert answer.status_code == 400 and "all three languages" in answer.text


def test_the_activity_list(db, sign_in):
    browser = sign_in("dentist.tirana")
    case = make_case(db, name="Demo Attività")
    other = make_case(db, phone="390000000002")
    with db:
        audit.record(db, case["clinic_id"], user(db, "desk.tirana").id, "open_case", case["id"])
        audit.record(db, case["clinic_id"], None, "auto_price", case["id"])
        audit.record(db, case["clinic_id"], user(db, "desk.tirana").id, "export", other["id"])
        audit.record(db, case["clinic_id"], user(db, "desk.tirana").id, "delete", 999)
        audit.record(db, 2, None, "settings")
    html = browser.get("/activity").text
    assert audit.ACTIONS["open_case"] in html and "the app" in html and "Demo Blerina" in html
    assert f'href="/cases/{case["id"]}"' in html and "Case 999" in html and "(deleted)" in html
    assert html.index("Deleted a patient") < html.index("Signed in")  # newest first
    assert "Changed the settings" not in html  # the other clinic's entry
    only = browser.get(f"/activity?case={case['id']}").text
    assert "Exported a patient" not in only and "Opened a case" in only
    assert browser.get("/activity?case=abc").status_code == 200
    assert browser.get("/activity?number=-4").status_code == 200


def test_the_activity_list_has_pages_of_100(db, sign_in):
    with db:
        for _ in range(150):
            audit.record(db, clinic(db)["id"], None, "auto_price", 1)
    browser = sign_in("dentist.tirana")
    first = browser.get("/activity").text
    assert "Page 1 of 2" in first and first.count("<tr>") == 101  # head row + 100
    second = browser.get("/activity?number=2").text
    assert "Page 2 of 2" in second and second.count("<tr>") == 1 + (151 - 100)
    assert browser.get("/activity?number=99").status_code == 200


def test_only_a_dentist_sees_the_activity(db, sign_in):
    answer = sign_in("desk.tirana").get("/activity")
    assert answer.status_code == 403 and "Only a dentist" in answer.text
