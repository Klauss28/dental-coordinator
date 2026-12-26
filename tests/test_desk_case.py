"""The case page: reading, drafts, writing, stale pages, details, pictures, privacy box."""

import re
from datetime import timedelta

import pytest

from conftest import JPEG, PNG, make_case, price_id, user
from dentdesk import cases, config, outbox, storage
from dentdesk.clinic import quotes
from test_desk_support import (
    LINK,
    activity,
    delivered,
    draft,
    fake_links,
    patient_writes,
    seen_of,
)


def page_of(browser, case):
    return browser.get(f"/cases/{case['id']}")


def test_opening_a_case_is_recorded_but_a_refused_form_is_not(db, sign_in):
    case = make_case(db)
    browser = sign_in("desk.tirana")
    assert page_of(browser, case).status_code == 200
    assert len(activity(db, "open_case")) == 1
    browser.post(f"/cases/{case['id']}/write", data={"text": "", "seen": "0"})
    assert len(activity(db, "open_case")) == 1


def test_the_page_shows_header_conversation_and_who_approved(db, sign_in):
    case = make_case(db, name="Demo Anna", language="en")
    mine = draft(db, case, "Hello Anna", author="person")
    with db:
        outbox.approve_and_send(db, user(db, "desk.tirana"), case["id"], mine)
    with db:
        outbox.send_price_answer(db, case, [outbox.PriceItem(price_id(db, "whitening"))])
    gone = draft(db, case, "A draft nobody wanted")
    with db:
        outbox.discard(db, user(db, "desk.tirana"), case["id"], gone)
    html = page_of(sign_in("desk.tirana"), case).text
    assert "Demo Anna" in html and "+390000000001" in html and "English" in html and "New" in html
    assert "Buongiorno" in html and "Hello Anna" in html
    assert "Approved by Demo Blerina" in html
    assert "Sent from the price folder, no person needed" in html
    assert "Discarded drafts (1)" in html and "<details" in html
    assert "More than 24 hours" not in html


def test_html_everywhere_is_escaped(db, sign_in):
    case = make_case(db, name="<img src=x onerror=alert(1)>")
    with db:
        db.execute(
            "UPDATE cases SET desk_reason = ?, needs_desk = 1, travel_text = ? WHERE id = ?",
            ("<b>reason</b>", '"><script>x</script>', case["id"]),
        )
    patient_writes(db, case, "<script>alert('m')</script>")
    draft(db, case, "<i>draft</i>", note="<u>note</u>")
    html = page_of(sign_in("desk.tirana"), case).text
    for raw in ("<img src=x", "<b>reason", "<script>", "<i>draft", "<u>note"):
        assert raw not in html, raw
    assert "&lt;script&gt;alert(" in html


def test_a_long_conversation_keeps_the_newest_close(db, sign_in):
    case = make_case(db)
    for number in range(40):
        patient_writes(db, case, f"Messaggio numero {number:02d}")
    html = page_of(sign_in("desk.tirana"), case).text
    assert "Earlier messages (" in html and 'href="#latest"' in html
    assert html.index("Earlier messages") < html.index("Messaggio numero 39")


def test_more_than_24_hours_of_silence_is_said(db, sign_in):
    case = make_case(db)
    with db:
        old = (config.now() - timedelta(hours=25)).isoformat(timespec="seconds")
        db.execute("UPDATE cases SET last_in_at = ? WHERE id = ?", (old, case["id"]))
    html = page_of(sign_in("desk.tirana"), case).text
    assert "More than 24 hours since the patient wrote." in html
    assert "approved by Meta in advance" in html


def test_approve_sends_the_text_in_the_box(db, sign_in):
    case = make_case(db)
    mid = draft(db, case, "Testo del bot")
    browser = sign_in("desk.tirana")
    seen = seen_of(page_of(browser, case).text)
    answer = browser.post(
        f"/cases/{case['id']}/drafts/{mid}",
        data={"action": "approve", "text": "Testo corretto da me", "seen": seen},
    )
    assert (answer.status_code, answer.headers["location"]) == (
        303,
        f"/cases/{case['id']}?done=sent",
    )
    assert delivered(db, case["id"]) == ["Testo corretto da me"]


def test_save_and_discard(db, sign_in):
    case = make_case(db)
    mid = draft(db, case, "Uno")
    browser = sign_in("desk.tirana")
    url = f"/cases/{case['id']}/drafts/{mid}"
    assert browser.post(url, data={"action": "save", "text": "Due"}).status_code == 303
    text = db.execute("SELECT text FROM messages WHERE id = ?", (mid,)).fetchone()[0]
    assert text == "Due" and delivered(db, case["id"]) == []
    assert browser.post(url, data={"action": "discard"}).status_code == 303
    assert (
        db.execute("SELECT status FROM messages WHERE id = ?", (mid,)).fetchone()[0] == "discarded"
    )
    again = browser.post(url, data={"action": "discard"})
    assert again.status_code == 409 and "gone" in again.text


def test_a_patient_who_wrote_again_stops_the_approval_and_the_text_stays(db, sign_in):
    """Two people at once: the page was loaded, then the patient wrote."""
    case = make_case(db)
    mid = draft(db, case, "Vecchia risposta")
    browser = sign_in("desk.tirana")
    seen = seen_of(page_of(browser, case).text)
    patient_writes(db, case, "In realtà vorrei un'altra cosa")
    answer = browser.post(
        f"/cases/{case['id']}/drafts/{mid}",
        data={"action": "approve", "text": "Il mio testo <b>speciale</b>", "seen": seen},
    )
    assert answer.status_code == 409
    assert "The patient wrote again. Read it first." in answer.text
    assert "Il mio testo &lt;b&gt;speciale&lt;/b&gt;" in answer.text
    assert "In realtà vorrei" in answer.text
    assert delivered(db, case["id"]) == []


def test_two_people_cannot_send_the_same_draft_twice(db, sign_in):
    case = make_case(db)
    mid = draft(db, case, "Una volta sola")
    first, second = sign_in("desk.tirana"), sign_in("dentist.tirana")
    seen = seen_of(page_of(first, case).text)
    data = {"action": "approve", "text": "Una volta sola", "seen": seen}
    assert first.post(f"/cases/{case['id']}/drafts/{mid}", data=data).status_code == 303
    refused = second.post(f"/cases/{case['id']}/drafts/{mid}", data=data)
    assert refused.status_code == 409 and "gone" in refused.text
    assert delivered(db, case["id"]) == ["Una volta sola"]


def test_the_desk_cannot_approve_a_quote_and_the_page_says_so(db, sign_in):
    case = make_case(db)
    with db:
        quote_id = db.execute(
            """INSERT INTO quotes (clinic_id, case_id, version, created_at)
               VALUES (?, ?, 1, ?)""",
            (case["clinic_id"], case["id"], config.stamp()),
        ).lastrowid
    mid = draft(db, case, "Il preventivo", kind="quote", quote_id=quote_id)
    browser = sign_in("desk.tirana")
    answer = browser.post(
        f"/cases/{case['id']}/drafts/{mid}",
        data={
            "action": "approve",
            "text": "Il preventivo",
            "seen": seen_of(page_of(browser, case).text),
        },
    )
    assert answer.status_code == 409 and "Only a dentist can approve a quote." in answer.text
    assert delivered(db, case["id"]) == []


def test_writing_yourself_goes_out_at_once_and_drops_waiting_bot_replies(db, sign_in):
    case = make_case(db)
    bot = draft(db, case, "Risposta del bot")
    kept = draft(db, case, "Orari delle visite", kind="visits")
    browser = sign_in("desk.tirana")
    seen = seen_of(page_of(browser, case).text)
    answer = browser.post(f"/cases/{case['id']}/write", data={"text": "Ci penso io", "seen": seen})
    assert answer.status_code == 303
    assert delivered(db, case["id"]) == ["Ci penso io"]
    status = {row["id"]: row["status"] for row in db.execute("SELECT id, status FROM messages")}
    assert status[bot] == "discarded" and status[kept] == "draft"
    sent = db.execute(
        "SELECT author, approved_by FROM messages WHERE text = 'Ci penso io'"
    ).fetchone()
    assert sent["author"] == "person" and sent["approved_by"] == user(db, "desk.tirana").id


def test_writing_after_the_patient_wrote_again_sends_nothing_and_keeps_the_text(db, sign_in):
    case = make_case(db)
    browser = sign_in("desk.tirana")
    seen = seen_of(page_of(browser, case).text)
    patient_writes(db, case)
    answer = browser.post(
        f"/cases/{case['id']}/write", data={"text": "Non perdere questo", "seen": seen}
    )
    assert answer.status_code == 409 and "The patient wrote again." in answer.text
    assert "Non perdere questo" in answer.text and delivered(db, case["id"]) == []
    assert db.execute("SELECT COUNT(*) FROM messages WHERE direction = 'out'").fetchone()[0] == 0


def test_an_empty_message_is_refused(db, sign_in):
    case = make_case(db)
    answer = sign_in("desk.tirana").post(
        f"/cases/{case['id']}/write", data={"text": "  ", "seen": "1"}
    )
    assert answer.status_code == 409 and "empty" in answer.text


def test_mark_as_handled_does_not_clear_a_flag_for_a_newer_message(db, sign_in):
    case = make_case(db)
    with db:
        cases.flag(db, case["id"], "asked for a discount", urgent=True)
    browser = sign_in("desk.tirana")
    html = page_of(browser, case).text
    assert "Mark as handled" in html and "asked for a discount" in html
    seen = seen_of(html)
    patient_writes(db, case)
    answer = browser.post(f"/cases/{case['id']}/handled", data={"seen": seen})
    assert answer.status_code == 409 and "The patient wrote again." in answer.text
    assert cases.get(db, case["clinic_id"], case["id"])["needs_desk"] == 1
    seen = seen_of(page_of(browser, case).text)
    assert browser.post(f"/cases/{case['id']}/handled", data={"seen": seen}).status_code == 303
    row = cases.get(db, case["clinic_id"], case["id"])
    assert (row["needs_desk"], row["urgent"], row["desk_reason"]) == (0, 0, "")


def test_details_and_closing_withdraws_the_link(db, sign_in, monkeypatch):
    calls = fake_links(monkeypatch)
    case = make_case(db)
    browser = sign_in("desk.tirana")
    base = {
        "name": "Demo Nuovo Nome",
        "language": "fr",
        "stage": "collecting",
        "travel_text": "in marzo",
    }
    assert browser.post(f"/cases/{case['id']}/details", data=base).status_code == 303
    row = cases.get(db, case["clinic_id"], case["id"])
    assert (row["name"], row["language"], row["stage"], row["travel_text"]) == (
        "Demo Nuovo Nome", "fr", "collecting", "in marzo",
    )  # fmt: skip
    assert calls == []
    browser.post(f"/cases/{case['id']}/details", data=base | {"stage": "closed"})
    assert calls == [("withdraw", case["id"])]
    bad = browser.post(
        f"/cases/{case['id']}/details", data=base | {"stage": "nope", "name": "Tenuto"}
    )
    assert bad.status_code == 400 and "Tenuto" in bad.text


def test_wishes_can_be_added_changed_and_removed(db, sign_in):
    case = make_case(db)
    browser = sign_in("desk.tirana")
    implant, crown = price_id(db, "implant"), price_id(db, "zirconia-crown")
    every = [price_id(db, code) for code in ("implant", "zirconia-crown", "veneer")]
    url = f"/cases/{case['id']}/wishes"

    def send(want, quantities):
        data = {"price_id": every, "qty": quantities, "want": want}
        return browser.post(url, data=data)

    def stored():
        rows = db.execute("SELECT price_id, quantity FROM wishes WHERE case_id = ?", (case["id"],))
        return {row["price_id"]: row["quantity"] for row in rows}

    assert send([implant, crown], ["2", "", ""]).status_code == 303
    assert stored() == {implant: 2, crown: None}
    assert send([crown], ["", "4", ""]).status_code == 303
    assert stored() == {crown: 4}
    bad = send([crown], ["", "99", ""])
    assert bad.status_code == 400 and "1 to 32" in bad.text and stored() == {crown: 4}
    assert send([], ["", "", ""]).status_code == 303 and stored() == {}


def test_start_a_quote_shows_only_without_a_quote(db, sign_in, monkeypatch):
    case = make_case(db)
    seen_calls = []
    monkeypatch.setattr(
        quotes, "draft_from_wishes", lambda db, case: seen_calls.append(case["id"]) or 1
    )
    browser = sign_in("dentist.tirana")
    assert "Start a quote" in page_of(browser, case).text
    assert browser.post(f"/cases/{case['id']}/quote/start").status_code == 303
    assert seen_calls == [case["id"]]
    with db:
        db.execute(
            "INSERT INTO quotes (clinic_id, case_id, version, created_at) VALUES (?, ?, 1, ?)",
            (case["clinic_id"], case["id"], config.stamp()),
        )
    assert "Start a quote" not in page_of(browser, case).text


def test_xrays_are_listed_and_opened_in_full_only_when_asked(db, sign_in):
    case = make_case(db)
    with db:
        first = storage.save(db, case, PNG, "chat")
        second = storage.save(db, case, JPEG, "link")
    browser = sign_in("desk.tirana")
    html = page_of(browser, case).text
    assert f'href="/files/{first}"' in html and f'src="/files/{second}/small"' in html
    assert "in the chat" in html and "by private link" in html
    assert "no consent is recorded" in html
    assert "interpret" not in html.lower() and "analys" not in html.lower()
    thumb = browser.get(f"/files/{first}/small")
    assert thumb.status_code == 200 and activity(db, "open_file") == []
    full = browser.get(f"/files/{second}")
    assert full.status_code == 200 and full.content == JPEG
    assert full.headers["content-type"] == "image/jpeg"
    assert (
        full.headers["content-disposition"] == f'inline; filename="case-{case["id"]}-picture-2.jpg"'
    )
    assert full.headers["cache-control"] == "no-store"
    assert len(activity(db, "open_file")) == 1


def test_no_warning_when_consent_is_there(db, sign_in):
    case = make_case(db)
    with db:
        storage.save(db, case, PNG, "chat")
        cases.give_consent(db, case["id"], "chat")
    assert "no consent is recorded" not in page_of(sign_in("desk.tirana"), case).text


def test_a_picture_missing_from_the_disk_is_a_404_page_not_a_crash(db, sign_in):
    case = make_case(db)
    with db:
        file_id = storage.save(db, case, PNG, "chat")
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    storage.path_of(row).unlink()
    browser = sign_in("desk.tirana")
    answer = browser.get(f"/files/{file_id}")
    assert answer.status_code == 404 and "no longer on this computer" in answer.text
    assert browser.get(f"/files/{file_id}/small").status_code == 404
    assert activity(db, "open_file") == []


def test_consent_by_hand_and_removing_it(db, sign_in):
    case = make_case(db)
    browser = sign_in("desk.tirana")
    assert "No consent is recorded" in page_of(browser, case).text
    browser.post(f"/cases/{case['id']}/consent", data={"action": "give"})
    html = page_of(browser, case).text
    assert "recorded by hand at the desk" in html and "Notice version: draft-" in html
    row = cases.get(db, case["clinic_id"], case["id"])
    assert row["consent_source"] == "desk"
    browser.post(f"/cases/{case['id']}/consent", data={"action": "remove"})
    assert cases.get(db, case["clinic_id"], case["id"])["consent_at"] is None
    assert len(activity(db, "consent")) == 2
    assert browser.post(f"/cases/{case['id']}/consent", data={"action": "x"}).status_code == 400


@pytest.mark.parametrize(
    ("language", "start"), [("it", "Buongiorno"), ("fr", "Bonjour"), ("en", "Hello")]
)
def test_a_new_upload_link_goes_into_a_draft_in_the_patients_language(
    db, sign_in, monkeypatch, language, start
):
    calls = fake_links(monkeypatch)
    case = make_case(db, language=language)
    browser = sign_in("desk.tirana")
    answer = browser.post(f"/cases/{case['id']}/link/make")
    assert answer.headers["location"] == f"/cases/{case['id']}?done=link#drafts"
    row = db.execute("SELECT * FROM messages WHERE status = 'draft'").fetchone()
    assert row["text"].startswith(start) and LINK in row["text"]
    assert delivered(db, case["id"]) == []  # nothing goes out until a person approves
    assert calls == [("make", case["id"])]
    browser.post(f"/cases/{case['id']}/link/withdraw")
    assert calls[-1] == ("withdraw", case["id"])
    assert len(activity(db, "make_link")) == 1 and len(activity(db, "withdraw_link")) == 1


def test_the_note_on_an_unreadable_message_is_shown(db, sign_in):
    case = make_case(db)
    with db:
        db.execute("UPDATE messages SET note = 'Not a text <b>' WHERE case_id = ?", (case["id"],))
    assert "Not a text &lt;b&gt;" in sign_in("desk.tirana").get(f"/cases/{case['id']}").text


@pytest.mark.parametrize("odd", ["²", "٣²", "9" * 5000, "-1", "1.5"])
def test_an_odd_number_is_refused_not_a_crash(db, sign_in, odd):
    case = make_case(db)
    dentist = sign_in("dentist.tirana")
    base, price = f"/cases/{case['id']}", price_id(db, "implant")
    wishes = {"price_id": price, "qty": odd, "want": price}
    assert dentist.post(f"{base}/wishes", data=wishes).status_code == 400
    visit = {"day": "2027-02-01", "at": "10:00", "minutes": odd[:5], "purpose": "first"}
    assert dentist.post(f"{base}/visits", data=visit).status_code == 409
    dentist.post(f"{base}/quote/start")
    quote = db.execute("SELECT id FROM quotes").fetchone()["id"]
    line = {"quote_id": quote, "description": "x", "quantity": odd, "price": "1"}
    assert dentist.post(f"{base}/quote/save", data=line).status_code == 409
    folder = {"quote_id": quote, "folder_price": price, "folder_quantity": odd[:5]}
    assert dentist.post(f"{base}/quote/save", data=folder).status_code == 409


def test_discarding_the_draft_with_a_link_ends_the_link(db, sign_in):
    case = make_case(db)
    desk = sign_in("desk.tirana")
    desk.post(f"/cases/{case['id']}/link/make")
    draft = db.execute("SELECT * FROM messages WHERE status = 'draft'").fetchone()
    link = draft["text"].split("http://")[1].split()[0].split("/", 1)[1]
    assert desk.get(f"/{link}").status_code == 200
    desk.post(f"/cases/{case['id']}/drafts/{draft['id']}", data={"action": "discard"})
    assert desk.get(f"/{link}").status_code == 404


def test_no_link_for_a_closed_case(db, sign_in):
    case = make_case(db)
    with db:
        cases.set_stage(db, case["id"], "closed")
    answer = sign_in("desk.tirana").post(f"/cases/{case['id']}/link/make")
    assert answer.status_code == 409 and "closed" in answer.text
    assert db.execute("SELECT COUNT(*) FROM upload_links").fetchone()[0] == 0


def test_the_page_shows_the_quote_as_it_was_sent(db, sign_in):
    case = make_case(db, name="Demo Prima")
    dentist, base = sign_in("dentist.tirana"), f"/cases/{case['id']}"
    with db:
        db.execute(
            "INSERT INTO wishes (case_id, clinic_id, price_id, quantity) VALUES (?, ?, ?, 1)",
            (case["id"], case["clinic_id"], price_id(db, "implant")),
        )
    dentist.post(f"{base}/quote/start")
    page = dentist.get(base).text
    fields = {
        name: re.search(rf'name="{name}" value="([^"]+)"', page)[1]
        for name in ("quote_id", "fingerprint")
    }
    assert dentist.post(f"{base}/quote/approve", data=fields).status_code == 303
    details = {"name": "Demo Dopo", "language": "fr", "stage": "sent"}
    dentist.post(f"{base}/details", data=details)
    panel = dentist.get(base).text.split('id="quote"')[1].split("</section>")[0]
    assert "Buongiorno Demo Prima" in panel and "Demo Dopo" not in panel
