"""Trip, visits, calendar and the dates message. Today is 2026-12-28, a Monday, in Tirana."""

import pytest

from conftest import make_case, user
from dentdesk import cases, config, outbox
from dentdesk.clinic import plan

pytest_plugins = ["test_clinic_support"]


def fresh(db, case):
    return cases.get(db, case["clinic_id"], case["id"])


def add(db, case, day="2027-01-11", at="10:00", minutes="60", purpose="treatment"):
    with db:
        return plan.add_visit(db, fresh(db, case), day, at, minutes, purpose)


def events(db):
    return [
        (r["title"], r["starts_at"], r["ends_at"])
        for r in db.execute("SELECT * FROM calendar_events ORDER BY starts_at")
    ]


def refused(db, case, *args, **more):
    with pytest.raises(plan.Refused) as error, db:
        plan.add_visit(db, fresh(db, case), *args, **more)
    return str(error.value)


def test_adding_a_visit_books_the_case_and_fills_the_calendar(db, sign_in, case_page):
    case = make_case(db, name="Demo Paziente")
    answer = sign_in("desk.tirana").post(
        f"/cases/{case['id']}/visits",
        data={"day": "2027-01-11", "at": "10:00", "minutes": "90", "purpose": "first"},
    )
    assert answer.status_code == 303
    assert answer.headers["location"] == f"/cases/{case['id']}?done=saved#plan"
    visit = db.execute("SELECT * FROM visits").fetchone()
    assert visit["starts_at"] == "2027-01-11T10:00:00+01:00"
    assert (visit["minutes"], visit["purpose"], visit["status"]) == (90, "first", "planned")
    assert events(db) == [
        (
            f"Case {case['id']}: visit 1 of 1",
            "2027-01-11T10:00:00+01:00",
            "2027-01-11T11:30:00+01:00",
        )
    ]
    assert fresh(db, case)["stage"] == "booked"
    assert (
        db.execute("SELECT COUNT(*) FROM activity WHERE action = 'change_visits'").fetchone()[0]
        == 1
    )


def test_titles_hold_nothing_about_the_patient(db):
    case = make_case(db, name="Demo Paziente", phone="390000000042")
    add(db, case)
    add(db, case, "2027-01-12")
    titles = [title for title, *_ in events(db)]
    assert titles == [f"Case {case['id']}: visit 1 of 2", f"Case {case['id']}: visit 2 of 2"]
    row = db.execute("SELECT * FROM calendar_events").fetchone()
    assert "Paziente" not in " ".join(str(v) for v in row) and "390000000042" not in str(tuple(row))


@pytest.mark.parametrize(
    ("args", "text"),
    [
        (("2026-12-27", "10:00", "60", "check"), "in the past"),
        (("2026-12-28", "00:00", "60", "check"), "in the past"),
        (("2027-01-11", "23:30", "60", "check"), "after 23:59"),
        (("2027-01-11", "10:00", "5", "check"), "minutes"),
        (("2027-01-11", "25:00", "60", "check"), "not a time"),
        (("nonsense", "10:00", "60", "check"), "not a date"),
        (("2027-01-11", "10:00", "60", "surgery"), "what the visit is for"),
        (("2027-03-28", "02:30", "60", "check"), "does not exist"),
    ],
)
def test_refused_visits(db, args, text):
    case = make_case(db)
    assert text in refused(db, case, *args)
    assert db.execute("SELECT COUNT(*) FROM visits").fetchone()[0] == 0
    assert events(db) == []
    assert fresh(db, case)["stage"] == "new"


def test_a_visit_may_end_exactly_at_2359_but_not_cross_midnight(db):
    case = make_case(db)
    add(db, case, at="22:00", minutes="119")
    assert "after 23:59" in refused(db, case, "2027-01-12", "23:00", "61", "check")


def test_visit_must_be_inside_the_trip(db):
    case = make_case(db)
    with db:
        assert plan.set_trip(db, case, "2027-01-10", "2027-01-14")
    assert "outside the trip" in refused(db, case, "2027-01-15", "10:00", "60", "check")
    add(db, case, "2027-01-14")


def test_trip_checks(db):
    case = make_case(db)
    for arrive, leave, text in [
        ("2027-01-14", "2027-01-10", "before the arrival"),
        ("2027-01-14", "", "both"),
        ("x", "2027-01-14", "not a date"),
    ]:
        with pytest.raises(plan.Refused, match=text), db:
            plan.set_trip(db, case, arrive, leave)


def test_trip_cannot_leave_a_visit_outside_and_names_it(db, sign_in, case_page):
    case = make_case(db)
    add(db, case, "2027-01-20", "15:30")
    answer = sign_in("desk.tirana").post(
        f"/cases/{case['id']}/trip", data={"arrive_on": "2027-01-10", "leave_on": "2027-01-15"}
    )
    assert answer.status_code == 409
    assert "20 Jan 2027, 15:30" in case_page[-1][1] and "outside the trip" in case_page[-1][1]
    assert fresh(db, case)["arrive_on"] is None
    assert (
        sign_in("desk.tirana")
        .post(
            f"/cases/{case['id']}/trip", data={"arrive_on": "2027-01-18", "leave_on": "2027-01-22"}
        )
        .status_code
        == 303
    )
    assert fresh(db, case)["leave_on"] == "2027-01-22"


def test_same_patient_may_not_overlap_but_other_patients_only_warn(db, sign_in):
    first = make_case(db, phone="390000000001")
    second = make_case(db, phone="390000000002")
    add(db, first, at="10:00", minutes="60")
    assert "already has a visit" in refused(db, first, "2027-01-11", "10:30", "60", "check")
    add(db, first, at="11:00")  # touching is fine
    add(db, second, at="10:30")  # another patient: allowed, with a warning
    warned = plan.panel(db, fresh(db, second))["visits"][0]
    assert warned["clashes"] == [f"Case {first['id']}"]
    assert plan.panel(db, fresh(db, first))["visits"][0]["clashes"] == [f"Case {second['id']}"]


def test_overlap_across_clinics_is_not_a_clash(db):
    one = make_case(db, phone="390000000001")
    other = make_case(db, "demo-durres", phone="390000000009")
    add(db, one)
    add(db, other)
    assert plan.panel(db, fresh(db, other))["visits"][0]["clashes"] == []


def test_move_and_cancel_follow_into_the_calendar(db, sign_in, case_page):
    case = make_case(db)
    visit_id = add(db, case)
    desk = sign_in("desk.tirana")
    answer = desk.post(
        f"/cases/{case['id']}/visits/{visit_id}/move",
        data={"day": "2027-01-13", "at": "14:15", "minutes": "45"},
    )
    assert answer.status_code == 303
    assert events(db) == [
        (
            f"Case {case['id']}: visit 1 of 1",
            "2027-01-13T14:15:00+01:00",
            "2027-01-13T15:00:00+01:00",
        )
    ]
    assert desk.post(f"/cases/{case['id']}/visits/{visit_id}/cancel").status_code == 303
    assert events(db) == []
    assert db.execute("SELECT status, event_id FROM visits").fetchone()[:] == ("cancelled", None)
    assert desk.post(f"/cases/{case['id']}/visits/{visit_id}/cancel").status_code == 409
    assert (
        desk.post(
            f"/cases/{case['id']}/visits/{visit_id}/move", data={"day": "2027-01-14", "at": "10:00"}
        ).status_code
        == 409
    )


def test_move_into_the_past_is_refused(db, sign_in, case_page):
    case = make_case(db)
    visit_id = add(db, case)
    answer = sign_in("desk.tirana").post(
        f"/cases/{case['id']}/visits/{visit_id}/move",
        data={"day": "2026-12-01", "at": "10:00", "minutes": "60"},
    )
    assert answer.status_code == 409
    assert db.execute("SELECT starts_at FROM visits").fetchone()[0] == "2027-01-11T10:00:00+01:00"


def test_summer_time_offsets(db):
    case = make_case(db)
    add(db, case, "2027-03-27", "14:00")  # before the change: +01:00
    add(db, case, "2027-03-29", "14:00")  # after it: +02:00
    starts = [r[0] for r in db.execute("SELECT starts_at FROM visits ORDER BY starts_at")]
    assert starts == ["2027-03-27T14:00:00+01:00", "2027-03-29T14:00:00+02:00"]


def test_a_visit_across_the_change_lasts_real_minutes(db):
    case = make_case(db)
    add(db, case, "2027-03-28", "01:30", "90")  # 02:00 jumps to 03:00: it ends at 04:00
    assert events(db)[0][1:] == ("2027-03-28T01:30:00+01:00", "2027-03-28T04:00:00+02:00")


def test_overlap_is_found_across_the_change(db):
    one = make_case(db, phone="390000000001")
    two = make_case(db, phone="390000000002")
    add(db, one, "2027-03-28", "01:30", "60")  # ends 03:30 summer time
    add(db, two, "2027-03-28", "03:15", "30")
    assert plan.panel(db, fresh(db, two))["visits"][0]["clashes"] == [f"Case {one['id']}"]


# ---- the message with the dates --------------------------------------------------------------


def dates_drafts(db, status="draft"):
    return db.execute(
        "SELECT * FROM messages WHERE kind = 'visits' AND status = ?", (status,)
    ).fetchall()


def test_dates_draft_in_italian(db, sign_in):
    case = make_case(db, name="Demo Paziente")
    with db:
        plan.set_trip(db, case, "2027-01-10", "2027-01-14")
    add(db, case, "2027-01-11", "10:00", "60", "first")
    add(db, case, "2027-01-13", "15:30", "90", "treatment")
    answer = sign_in("desk.tirana").post(f"/cases/{case['id']}/visits/draft-message")
    assert answer.status_code == 303
    assert answer.headers["location"].endswith("?done=drafted#plan")
    (message,) = dates_drafts(db)
    assert message["text"] == (
        "Buongiorno Demo Paziente,\n"
        "ecco le date per le visite presso Demo Dental Tirana:\n\n"
        "Il suo viaggio: arrivo domenica 10 gennaio 2027, partenza giovedì 14 gennaio 2027.\n\n"
        "Le visite:\n"
        "• lunedì 11 gennaio 2027, ore 10:00 (60 min): prima visita\n"
        "• mercoledì 13 gennaio 2027, ore 15:30 (90 min): trattamento\n\n"
        "Gli orari sono in ora di Tirana. "
        "Ci faccia sapere se queste date vanno bene o se qualcosa deve cambiare."
    )
    assert db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("fr", "• lundi 11 janvier 2027, à 10:00 (60 min) : première consultation"),
        ("en", "• Monday 11 January 2027, 10:00 (60 min): first visit"),
    ],
)
def test_dates_draft_other_languages(db, language, expected):
    case = make_case(db, language=language, name="")
    add(db, case, "2027-01-11", "10:00", "60", "first")
    with db:
        plan.draft_dates(db, fresh(db, case))
    text = dates_drafts(db)[0]["text"]
    assert expected in text
    assert ("Tirana" in text) and text.startswith(("Bonjour,", "Hello,"))


def test_a_new_dates_draft_replaces_the_waiting_one(db):
    case = make_case(db)
    add(db, case)
    with db:
        plan.draft_dates(db, fresh(db, case))
        plan.draft_dates(db, fresh(db, case))
    assert len(dates_drafts(db)) == 1 and len(dates_drafts(db, "discarded")) == 1


def test_no_draft_without_a_visit(db, sign_in, case_page):
    case = make_case(db)
    assert (
        sign_in("desk.tirana").post(f"/cases/{case['id']}/visits/draft-message").status_code == 409
    )


def test_changing_a_visit_discards_the_waiting_draft(db):
    case = make_case(db)
    visit_id = add(db, case)
    with db:
        plan.draft_dates(db, fresh(db, case))
    with db:
        plan.move_visit(db, fresh(db, case), visit_id, "2027-01-12", "10:00", "60")
    assert dates_drafts(db) == [] and len(dates_drafts(db, "discarded")) == 1


def test_panel_says_when_the_sent_dates_are_out_of_date(db):
    case = make_case(db)
    visit_id = add(db, case)
    with db:
        message = plan.draft_dates(db, fresh(db, case))
        outbox.approve_and_send(
            db, __import__("conftest").user(db, "desk.tirana"), case["id"], message
        )
    assert plan.panel(db, fresh(db, case))["stale"] is False
    with db:
        plan.move_visit(db, fresh(db, case), visit_id, "2027-01-12", "10:00", "60")
    assert plan.panel(db, fresh(db, case))["stale"] is True
    with db:
        plan.draft_dates(db, fresh(db, case))
    assert plan.panel(db, fresh(db, case))["stale"] is False  # a new draft waits
    assert plan.panel(db, fresh(db, case))["draft_waiting"] is True


# ---- calendar page, isolation, deleting --------------------------------------------------------


def test_calendar_page_lists_own_clinic_from_today(db, sign_in):
    mine = make_case(db, name="Demo Paziente")
    other = make_case(db, "demo-durres", phone="390000000007", name="Demo Altro")
    add(db, mine, "2027-01-11", "10:00")
    add(db, other, "2027-01-11", "10:00")
    with db:
        db.execute(
            "INSERT INTO calendar_events VALUES ('old', ?, 'Old event', "
            "'2026-12-01T09:00:00+01:00', '2026-12-01T10:00:00+01:00')",
            (mine["clinic_id"],),
        )
    page = sign_in("desk.tirana").get("/calendar").text
    assert f"/cases/{mine['id']}" in page and "Demo Paziente" in page
    assert "10:00-11:00" in page and "Mon 11 Jan 2027" in page
    assert "Demo Altro" not in page and f"Case {other['id']}:" not in page
    assert "Old event" not in page
    past = sign_in("desk.tirana").get("/calendar?past=1").text
    assert "Old event" in past and "Demo Paziente" not in past
    assert "Demo Paziente" not in sign_in("desk.durres").get("/calendar").text


def test_empty_calendar(sign_in):
    assert "No visit is planned" in sign_in("dentist.tirana").get("/calendar").text


def test_other_clinic_gets_404_on_every_plan_route(db, sign_in, case_page):
    case = make_case(db)
    visit_id = add(db, case)
    other = sign_in("dentist.durres")
    base = f"/cases/{case['id']}"
    for path, data in [
        ("/trip", {"arrive_on": "2027-01-10", "leave_on": "2027-01-12"}),
        ("/visits", {"day": "2027-01-11", "at": "12:00", "minutes": "60", "purpose": "check"}),
        (f"/visits/{visit_id}/move", {"day": "2027-01-12", "at": "10:00", "minutes": "60"}),
        (f"/visits/{visit_id}/cancel", {}),
        ("/visits/draft-message", {}),
        ("/reminders/1/skip", {}),
    ]:
        assert other.post(base + path, data=data).status_code == 404, path
    assert db.execute("SELECT COUNT(*) FROM visits").fetchone()[0] == 1
    assert fresh(db, case)["arrive_on"] is None


def test_a_visit_of_another_case_cannot_be_reached(db, sign_in, case_page):
    mine = make_case(db, phone="390000000001")
    theirs = make_case(db, phone="390000000002")
    visit_id = add(db, theirs)
    answer = sign_in("desk.tirana").post(f"/cases/{mine['id']}/visits/{visit_id}/cancel")
    assert answer.status_code == 409
    assert db.execute("SELECT status FROM visits").fetchone()[0] == "planned"


def test_forget_case_removes_its_events_only(db):
    one = make_case(db, phone="390000000001")
    two = make_case(db, phone="390000000002")
    add(db, one)
    add(db, two, "2027-01-12")
    with db:
        plan.forget_case(db, one["id"])
    assert [title for title, *_ in events(db)] == [f"Case {two['id']}: visit 1 of 1"]


def test_visit_panel_html_is_escaped(db):
    from dentdesk.web.render import templates
    from test_clinic_support import in_days  # noqa: F401

    case = make_case(db)
    with db:
        db.execute(
            "UPDATE cases SET travel_text = '<script>x</script>' WHERE id = ?", (case["id"],)
        )
    case = fresh(db, case)
    html = templates.get_template("clinic/_plan.html").render(case=case, plan=plan.panel(db, case))
    assert "<script>x" not in html and "&lt;script&gt;" in html
    assert config.today()


def test_the_plan_warns_when_the_quote_ends_before_the_trip(db, sign_in):
    case = make_case(db)
    with db:
        db.execute(
            "INSERT INTO quotes (clinic_id, case_id, version, status, valid_until, created_at, "
            "approved_by, approved_at) VALUES (?, ?, 1, 'approved', '2027-02-10', ?, ?, ?)",
            (
                case["clinic_id"],
                case["id"],
                config.stamp(),
                user(db, "dentist.tirana").id,
                config.stamp(),
            ),
        )
    desk, warning = sign_in("desk.tirana"), "before the trip and the visits are over"
    assert warning not in desk.get(f"/cases/{case['id']}").text
    add(db, case, "2027-02-10")
    assert warning not in desk.get(f"/cases/{case['id']}").text
    add(db, case, "2027-02-11")
    assert warning in desk.get(f"/cases/{case['id']}").text


def test_a_draft_quote_follows_a_trip_saved_later(db, sign_in):
    case = make_case(db)
    desk, base = sign_in("desk.tirana"), f"/cases/{case['id']}"
    desk.post(f"{base}/quote/start")
    trip = {"arrive_on": "2027-10-04", "leave_on": "2027-10-11"}
    assert desk.post(f"{base}/trip", data=trip).status_code == 303
    quote = db.execute("SELECT * FROM quotes").fetchone()
    assert (quote["status"], quote["valid_until"]) == ("draft", "2027-10-11")
    with db:
        db.execute("UPDATE quotes SET valid_until = '2027-09-01'")  # the dentist's own choice
    page = desk.get(base).text.split('id="quote"')[1].split("</section>")[0]
    assert "Check the date before you approve it" in page
    earlier = {"arrive_on": "2027-08-01", "leave_on": "2027-08-05"}
    assert desk.post(f"{base}/trip", data=earlier).status_code == 303
    assert db.execute("SELECT valid_until FROM quotes").fetchone()[0] == "2027-09-01"
