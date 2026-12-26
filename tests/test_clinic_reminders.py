"""Aftercare reminders. Rules of the demo clinic: 1, 14 and 180 days after the last visit."""

import threading

from conftest import clinic_id, make_case, user
from dentdesk import cases, outbox
from dentdesk.clinic import plan, reminders
from dentdesk.db import connect

pytest_plugins = ["test_clinic_support"]


def fresh(db, case):
    return cases.get(db, case["clinic_id"], case["id"])


def add(db, case, day="2027-01-11", at="10:00"):
    with db:
        return plan.add_visit(db, fresh(db, case), day, at, "60", "treatment")


def rows(db, case, status=None):
    sql = "SELECT * FROM reminders WHERE case_id = ?" + (" AND status = ?" if status else "")
    args = (case["id"], status) if status else (case["id"],)
    return db.execute(sql + " ORDER BY due_on", args).fetchall()


def dues(db, case, status=None):
    return [r["due_on"] for r in rows(db, case, status)]


def today(monkeypatch, day):
    monkeypatch.setenv("DENTDESK_TODAY", day)


def test_one_reminder_per_active_rule_after_the_last_visit(db):
    case = make_case(db)
    add(db, case, "2027-01-11")
    assert dues(db, case) == ["2027-01-12", "2027-01-25", "2027-07-10"]
    add(db, case, "2027-01-13")  # a later visit moves them all
    assert dues(db, case, "waiting") == ["2027-01-14", "2027-01-27", "2027-07-12"]
    assert dues(db, case, "cancelled") == []


def test_no_planned_visit_means_no_reminder(db):
    case = make_case(db)
    visit_id = add(db, case)
    with db:
        plan.cancel_visit(db, fresh(db, case), visit_id)
    assert dues(db, case, "waiting") == []
    assert dues(db, case, "cancelled") == ["2027-01-12", "2027-01-25", "2027-07-10"]


def test_inactive_rule_gives_none(db):
    with db:
        db.execute("UPDATE aftercare_rules SET active = 0 WHERE days_after = 14")
    case = make_case(db)
    add(db, case)
    assert dues(db, case) == ["2027-01-12", "2027-07-10"]


def test_moving_a_visit_moves_waiting_reminders(db):
    case = make_case(db)
    visit_id = add(db, case, "2027-01-11")
    with db:
        plan.move_visit(db, fresh(db, case), visit_id, "2027-01-20", "10:00", "60")
    assert dues(db, case, "waiting") == ["2027-01-21", "2027-02-03", "2027-07-19"]
    assert len(rows(db, case)) == 3  # moved, not duplicated


def test_recalculation_is_stable(db):
    case = make_case(db)
    add(db, case)
    with db:
        reminders.recalculate(db, case["id"])
        reminders.recalculate(db, case["id"])
    assert len(rows(db, case)) == 3


def test_due_reminder_becomes_a_draft_with_the_rule_text_and_name(db, monkeypatch):
    case = make_case(db, name="Demo Paziente")
    add(db, case)
    today(monkeypatch, "2027-01-12")
    assert reminders.make_due(db, case["clinic_id"]) == 1
    (draft,) = db.execute("SELECT * FROM messages WHERE kind = 'reminder'").fetchall()
    assert draft["status"] == "draft" and draft["author"] == "bot"
    assert draft["text"].startswith("Buongiorno Demo Paziente, qui è la clinica.")
    assert dues(db, case, "drafted") == ["2027-01-12"]
    assert db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 0
    assert fresh(db, case)["stage"] == "aftercare"


def test_greeting_is_added_when_the_text_has_none(db, monkeypatch):
    with db:
        db.execute("UPDATE aftercare_rules SET text_fr = 'La clinique pense à vous.'")
    case = make_case(db, language="fr", name="Demo Client")
    add(db, case)
    today(monkeypatch, "2027-01-12")
    reminders.make_due(db, case["clinic_id"])
    assert db.execute("SELECT text FROM messages WHERE kind = 'reminder'").fetchone()[0] == (
        "Bonjour Demo Client,\nLa clinique pense à vous."
    )


def test_nothing_is_due_before_its_day(db, monkeypatch):
    case = make_case(db)
    add(db, case)
    today(monkeypatch, "2027-01-11")
    assert reminders.make_due(db, case["clinic_id"]) == 0
    assert db.execute("SELECT COUNT(*) FROM messages WHERE kind = 'reminder'").fetchone()[0] == 0


def test_two_overdue_give_one_draft_and_cancel_the_older(db, monkeypatch):
    case = make_case(db)
    add(db, case)
    today(monkeypatch, "2027-02-01")  # the 1-day and 14-day ones are both overdue
    assert reminders.make_due(db, case["clinic_id"]) == 1
    assert dues(db, case, "drafted") == ["2027-01-25"]
    assert dues(db, case, "cancelled") == ["2027-01-12"]
    assert dues(db, case, "waiting") == ["2027-07-10"]
    (draft,) = db.execute("SELECT * FROM messages WHERE kind = 'reminder'").fetchall()
    assert "due settimane" in draft["text"]


def test_make_due_is_idempotent(db, monkeypatch):
    case = make_case(db)
    add(db, case)
    today(monkeypatch, "2027-01-12")
    assert reminders.make_due(db, case["clinic_id"]) == 1
    assert reminders.make_due(db, case["clinic_id"]) == 0
    assert db.execute("SELECT COUNT(*) FROM messages WHERE kind = 'reminder'").fetchone()[0] == 1


def test_two_requests_at_once_make_one_draft(db, monkeypatch):
    case = make_case(db)
    add(db, case)
    today(monkeypatch, "2027-01-12")
    results = []

    def run():
        own = connect()
        try:
            results.append(reminders.make_due(own, case["clinic_id"]))
        finally:
            own.close()

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [0, 0, 0, 1]
    assert db.execute("SELECT COUNT(*) FROM messages WHERE kind = 'reminder'").fetchone()[0] == 1


def test_closed_case_gets_none(db, monkeypatch):
    case = make_case(db)
    add(db, case)
    with db:
        cases.set_stage(db, case["id"], "closed")
    today(monkeypatch, "2027-02-01")
    assert reminders.make_due(db, case["clinic_id"]) == 0
    assert fresh(db, case)["stage"] == "closed"


def test_only_the_clinics_own_cases(db, monkeypatch):
    other = make_case(db, "demo-durres", phone="390000000009")
    add(db, other)
    today(monkeypatch, "2027-02-01")
    assert reminders.make_due(db, clinic_id(db)) == 0
    assert reminders.make_due(db, clinic_id(db, "demo-durres")) == 1


def test_case_moves_to_aftercare_when_the_last_visit_is_over_even_if_nothing_is_due(
    db, monkeypatch
):
    with db:
        db.execute("UPDATE aftercare_rules SET active = 0")
    case = make_case(db)
    add(db, case)
    assert fresh(db, case)["stage"] == "booked"
    today(monkeypatch, "2027-01-10")
    reminders.make_due(db, case["clinic_id"])
    assert fresh(db, case)["stage"] == "booked"
    today(monkeypatch, "2027-01-12")
    assert reminders.make_due(db, case["clinic_id"]) == 0
    assert fresh(db, case)["stage"] == "aftercare"


def test_sent_reminder_stays_and_is_not_repeated(db, monkeypatch):
    case = make_case(db)
    visit_id = add(db, case)
    today(monkeypatch, "2027-01-12")
    reminders.make_due(db, case["clinic_id"])
    message = db.execute("SELECT id FROM messages WHERE kind = 'reminder'").fetchone()[0]
    with db:
        outbox.approve_and_send(db, user(db, "desk.tirana"), case["id"], message)
    assert dues(db, case, "sent") == ["2027-01-12"]
    today(monkeypatch, "2026-12-28")
    with db:
        plan.move_visit(db, fresh(db, case), visit_id, "2027-02-01", "10:00", "60")
    assert dues(db, case, "sent") == ["2027-01-12"]
    assert dues(db, case, "waiting") == [
        "2027-02-15",
        "2027-07-31",
    ]  # the 1-day rule is not repeated


def test_drafted_reminder_whose_day_moved_loses_its_draft_and_waits_again(db, monkeypatch):
    case = make_case(db)
    visit_id = add(db, case)
    today(monkeypatch, "2027-01-12")
    reminders.make_due(db, case["clinic_id"])
    today(monkeypatch, "2026-12-28")
    with db:
        plan.move_visit(db, fresh(db, case), visit_id, "2027-01-20", "10:00", "60")
    assert (
        db.execute(
            "SELECT COUNT(*) FROM messages WHERE kind = 'reminder' AND status = 'draft'"
        ).fetchone()[0]
        == 0
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM messages WHERE kind = 'reminder' AND status = 'discarded'"
        ).fetchone()[0]
        == 1
    )
    assert dues(db, case, "waiting") == ["2027-01-21", "2027-02-03", "2027-07-19"]
    assert dues(db, case, "drafted") == []


def test_discarded_draft_stays_skipped_after_recalculation(db, monkeypatch):
    case = make_case(db)
    add(db, case)
    today(monkeypatch, "2027-01-12")
    reminders.make_due(db, case["clinic_id"])
    message = db.execute("SELECT id FROM messages WHERE kind = 'reminder'").fetchone()[0]
    with db:
        outbox.discard(db, user(db, "desk.tirana"), case["id"], message)
        reminders.recalculate(db, case["id"])
    assert dues(db, case, "cancelled") == ["2027-01-12"]
    assert reminders.make_due(db, case["clinic_id"]) == 0


def test_skip_button(db, sign_in, case_page):
    case = make_case(db)
    add(db, case)
    first = rows(db, case)[0]
    desk = sign_in("desk.tirana")
    answer = desk.post(f"/cases/{case['id']}/reminders/{first['id']}/skip")
    assert answer.status_code == 303
    assert answer.headers["location"] == f"/cases/{case['id']}?done=saved#reminders"
    assert dues(db, case, "cancelled") == ["2027-01-12"]
    assert desk.post(f"/cases/{case['id']}/reminders/{first['id']}/skip").status_code == 409
    assert (
        db.execute("SELECT COUNT(*) FROM activity WHERE action = 'change_visits'").fetchone()[0]
        == 1
    )
    other = sign_in("desk.durres")
    last = rows(db, case)[-1]
    assert other.post(f"/cases/{case['id']}/reminders/{last['id']}/skip").status_code == 404
    assert dues(db, case, "waiting") == ["2027-01-25", "2027-07-10"]


def test_panel_lists_day_state_and_text(db):
    case = make_case(db)
    assert reminders.panel(db, case)["reminders"] == []
    add(db, case)
    panel = reminders.panel(db, fresh(db, case))
    assert [r["due_on"] for r in panel["reminders"]] == ["2027-01-12", "2027-01-25", "2027-07-10"]
    assert panel["reminders"][0]["state"] == "Waiting for its day"
    assert panel["reminders"][0]["preview"].startswith("Buongiorno, qui è la clinica")


def test_panel_html_is_escaped(db):
    from dentdesk.web.render import templates

    with db:
        db.execute("UPDATE aftercare_rules SET text_it = '<i>ciao</i>'")
    case = make_case(db)
    add(db, case)
    case = fresh(db, case)
    html = templates.get_template("clinic/_reminders.html").render(
        case=case, aftercare=reminders.panel(db, case)
    )
    assert "<i>ciao</i>" not in html and "&lt;i&gt;ciao" in html


def test_a_changed_rule_moves_what_still_waits(db, sign_in):
    case = make_case(db)
    add(db, case, "2027-01-11")
    rule = rows(db, case)[0]["rule_id"]
    browser = sign_in("dentist.tirana")
    text = {"text_it": "Ciao", "text_fr": "Salut", "text_en": "Hi"}
    address = f"/settings/aftercare/{rule}"
    answer = browser.post(address, data={"action": "save", "days_after": "3", **text})
    assert answer.status_code == 303
    assert dues(db, case, "waiting") == ["2027-01-14", "2027-01-25", "2027-07-10"]
    browser.post(address, data={"action": "switch"})
    assert dues(db, case, "waiting") == ["2027-01-25", "2027-07-10"]


def test_a_new_rule_does_not_reach_back_to_old_treatments(db, sign_in, monkeypatch):
    case = make_case(db)
    add(db, case, "2027-01-11")
    today(monkeypatch, "2027-03-01")
    text = {"text_it": "Ciao", "text_fr": "Salut", "text_en": "Hi"}
    browser = sign_in("dentist.tirana")
    browser.post("/settings/aftercare", data={"days_after": "7", **text})
    browser.post("/settings/aftercare", data={"days_after": "90", **text})
    assert "2027-01-18" not in dues(db, case)
    assert "2027-04-11" in dues(db, case, "waiting")
