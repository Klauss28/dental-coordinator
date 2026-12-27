"""The patient's doors: the webhook, the privacy notice, the upload page and the simulator."""

import hashlib
import hmac
import html
import json
import re

import pytest

from conftest import JPEG, PNG
from dentdesk import config, storage
from dentdesk.patient import links, public_routes
from dentdesk.patient import webhook_routes as hook
from patient_support import (
    DURRES,
    PHONE,
    TIRANA,
    approve,
    case_of,
    delivered,
    fast_db,  # noqa: F401 - the quick `db` of these tests
    last_draft,
    say,
    template_db,  # noqa: F401
)

SECRET = "test-secret"


@pytest.fixture(autouse=True)
def secrets_set(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", SECRET)
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-me")


def signed(body: bytes, secret: str = SECRET) -> dict:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"x-hub-signature-256": f"sha256={digest}", "content-type": "application/json"}


def post(visitor, payload, secret: str = SECRET, headers: dict | None = None):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return visitor.post(
        "/webhooks/whatsapp", content=body, headers=signed(body, secret) | (headers or {})
    )


def messages(db):
    return db.execute("SELECT * FROM messages WHERE direction = 'in' ORDER BY id").fetchall()


def text_payload(text="Buongiorno", message_id="wamid.1", number=TIRANA, phone=PHONE):
    return hook.payload_for(number, hook.text_message(phone, text, message_id))


# ---- the webhook ------------------------------------------------------------------------------


def test_whatsapps_one_time_check(visitor):
    ok = visitor.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "1234"},
    )
    assert (ok.status_code, ok.text) == (200, "1234")
    wrong = {"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "1234"}
    assert visitor.get("/webhooks/whatsapp", params=wrong).status_code == 403
    assert visitor.get("/webhooks/whatsapp").status_code == 403


def test_the_check_is_refused_when_no_token_is_set(visitor, monkeypatch):
    monkeypatch.delenv("WHATSAPP_VERIFY_TOKEN")
    params = {"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"}
    assert visitor.get("/webhooks/whatsapp", params=params).status_code == 403


def test_a_signed_message_is_stored_and_answered(visitor, db):
    answer = post(visitor, text_payload("Buongiorno, quanto costa un impianto?"))
    assert answer.status_code == 200
    assert [m["text"] for m in messages(db)] == ["Buongiorno, quanto costa un impianto?"]
    assert case_of(db)["last_in_at"] is not None
    assert len(delivered(db)) == 1 and "450 €" in delivered(db)[0]


@pytest.mark.parametrize("header", [None, "", "sha256=", "sha256=abc", "md5=abc", "garbage"])
def test_a_wrong_or_missing_signature_is_refused(visitor, db, header):
    body = json.dumps(text_payload()).encode()
    headers = {} if header is None else {"x-hub-signature-256": header}
    assert visitor.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 403
    assert messages(db) == []


def test_a_signature_made_with_another_secret_is_refused(visitor, db):
    assert post(visitor, text_payload(), secret="other").status_code == 403
    assert messages(db) == []


def test_a_signature_over_another_body_is_refused(visitor, db):
    headers = signed(b"something else")
    body = json.dumps(text_payload()).encode()
    assert visitor.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 403


def test_everything_is_refused_when_no_secret_is_set(visitor, db, monkeypatch):
    monkeypatch.delenv("WHATSAPP_APP_SECRET")
    body = json.dumps(text_payload()).encode()
    assert (
        visitor.post("/webhooks/whatsapp", content=body, headers=signed(body, "")).status_code
        == 403
    )
    assert messages(db) == []


def test_a_repeated_message_id_is_ignored(visitor, db):
    post(visitor, text_payload("Buongiorno"))
    post(visitor, text_payload("Buongiorno"))
    post(visitor, text_payload("Another text, same ID"))
    assert len(messages(db)) == 1 and len(drafts_of(db)) == 1


def drafts_of(db):
    return db.execute("SELECT * FROM messages WHERE status = 'draft'").fetchall()


def test_a_message_to_an_unknown_number_is_ignored(visitor, db):
    assert post(visitor, text_payload(number="999999999999")).status_code == 200
    assert db.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 0


def test_the_number_decides_the_clinic(visitor, db):
    post(visitor, text_payload(number=DURRES, message_id="a"))
    post(visitor, text_payload(number=TIRANA, message_id="b"))
    rows = db.execute(
        "SELECT k.slug FROM cases c JOIN clinics k ON k.id = c.clinic_id ORDER BY c.id"
    ).fetchall()
    assert [r["slug"] for r in rows] == ["demo-durres", "demo-tirana"]


def test_the_body_is_limited(visitor, db):
    big = b'{"x": "' + b"a" * (hook.MAX_BODY_BYTES + 10) + b'"}'
    assert post(visitor, big).status_code == 413
    declared = visitor.post(
        "/webhooks/whatsapp", content=b"{}", headers=signed(b"{}") | {"content-length": "99999999"}
    )
    assert declared.status_code == 413


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"",
        b"[]",
        b"null",
        b'"text"',
        b"\xff\xfe\x00",
        b"[" * 200000,
        b'{"object": "whatsapp_business_account"}',
        b'{"object": "whatsapp_business_account", "entry": [null, 1, "x", {"changes": "x"}]}',
        b'{"object": "whatsapp_business_account", "entry": [{"changes": [{"value": 5}]}]}',
        json.dumps(hook.payload_for(TIRANA, {"id": 5, "from": ["x"], "type": {"a": 1}})).encode(),
        json.dumps(
            hook.payload_for(TIRANA, {"id": "a", "from": "+39 000", "type": "text"})
        ).encode(),
        json.dumps(
            hook.payload_for(TIRANA, {"id": "a", "from": PHONE, "type": "text", "text": 7})
        ).encode(),
        json.dumps(hook.payload_for(TIRANA, {"id": "a", "from": PHONE, "type": "image"})).encode(),
        json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "changes": [
                            {"value": {"metadata": {"phone_number_id": TIRANA}, "statuses": [{}]}}
                        ]
                    }
                ],
            }
        ).encode(),
    ],
)
def test_odd_bodies_never_give_a_server_error(visitor, db, body):
    assert post(visitor, body).status_code == 200


def test_a_long_text_is_cut_and_odd_senders_are_ignored(visitor, db):
    post(visitor, text_payload("a" * 9000))
    assert len(messages(db)[0]["text"]) == hook.MAX_TEXT
    post(visitor, hook.payload_for(TIRANA, hook.text_message("12", "too short", "s")))
    post(visitor, hook.payload_for(TIRANA, hook.text_message("39abc00000", "letters", "l")))
    assert len(messages(db)) == 1


def test_no_message_text_phone_or_name_reaches_the_log(visitor, db, caplog, monkeypatch):
    def boom(*args):
        raise RuntimeError("secret patient text 390000000001")

    monkeypatch.setattr(hook.bot, "handle", boom)
    post(visitor, text_payload("my secret words"))
    assert "secret" not in caplog.text and PHONE not in caplog.text


# ---- pictures through the webhook ---------------------------------------------------------------


def test_a_picture_comes_from_the_media_folder_by_its_id(db):
    payload = hook.payload_for(TIRANA, hook.image_message(PHONE, "demo_xray_single_tooth", "ecco"))
    assert hook.process(db, payload) == 1
    row = db.execute("SELECT * FROM files").fetchone()
    assert (row["source"], row["media_type"], row["message_id"]) == ("chat", "image/png", 1)
    assert storage.path_of(row).read_bytes().startswith(b"\x89PNG")
    assert messages(db)[0]["text"] == "ecco"


@pytest.mark.parametrize(
    "media_id",
    [
        "../secret",
        "..\\secret",
        "a/b",
        "/etc/passwd",
        "C:/Windows/win",
        "",
        "x" * 101,
        "demo_xray_panoramic.png",
        "demo_xray_panoramic\x00",
        "demo xray",
        "ünï",
        "..",
        ".",
    ],
)
def test_a_media_id_cannot_point_anywhere_else(db, tmp_path, monkeypatch, media_id):
    (tmp_path / "media").mkdir()
    (tmp_path / "secret.png").write_bytes(PNG)
    (tmp_path / "media" / "good.png").write_bytes(PNG)
    monkeypatch.setenv("DENTDESK_MEDIA", str(tmp_path / "media"))
    source = hook.FolderMedia()
    assert source.fetch(media_id) is None
    assert source.fetch("good") == PNG
    assert source.fetch("missing") is None
    assert source.fetch(None) is None


def test_a_jpeg_is_read_too_and_a_huge_file_is_read_only_a_little(db, tmp_path, monkeypatch):
    monkeypatch.setenv("DENTDESK_MEDIA", str(tmp_path))
    (tmp_path / "photo.jpg").write_bytes(JPEG)
    (tmp_path / "huge.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * (storage.MAX_BYTES + 500))
    assert hook.FolderMedia().fetch("photo") == JPEG
    assert len(hook.FolderMedia().fetch("huge")) == storage.MAX_BYTES + 1


def test_a_file_that_is_no_picture_is_not_stored_and_is_flagged(db, tmp_path, monkeypatch):
    monkeypatch.setenv("DENTDESK_MEDIA", str(tmp_path))
    (tmp_path / "fake.png").write_bytes(b"MZ this is a program")
    hook.process(db, hook.payload_for(TIRANA, hook.image_message(PHONE, "fake")))
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    assert case_of(db)["needs_desk"] == 1


def test_files_written_for_a_failed_batch_are_removed_again(db, monkeypatch):
    real = storage.save
    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk problem")
        return real(*args, **kwargs)

    monkeypatch.setattr(storage, "save", second_fails)
    payload = hook.payload_for(TIRANA, hook.image_message(PHONE, "demo_xray_panoramic", "", "i1"))
    payload["entry"][0]["changes"][0]["value"]["messages"].append(
        hook.image_message(PHONE, "demo_xray_lower_arch", "", "i2")
    )
    assert hook.process(db, payload) == 0
    assert db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    folder = config.files_dir()
    assert not folder.exists() or list(folder.iterdir()) == []


# ---- the privacy notice ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "title", "draft"),
    [
        ("it", "Informativa sulla privacy", "Bozza: un avvocato"),
        ("fr", "Politique de confidentialité", "Projet : un avocat"),
        ("en", "Privacy notice", "Draft: a lawyer"),
    ],
)
def test_the_privacy_notice_in_three_languages(visitor, lang, title, draft):
    page = visitor.get(f"/privacy/demo-tirana?lang={lang}")
    assert page.status_code == 200
    assert f'<html lang="{lang}">' in page.text
    assert title in page.text and draft in page.text
    assert "privacy@tirana.example.test" in page.text and "Demo Dental Tirana" in page.text
    for other in ("it", "fr", "en"):
        assert f"/privacy/demo-tirana?lang={other}" in page.text
    assert "{" not in page.text.split("<main")[1]  # every placeholder was filled in


def test_the_notice_defaults_to_english_for_an_odd_language(visitor):
    assert 'lang="en"' in visitor.get("/privacy/demo-tirana?lang=xx").text
    assert 'lang="en"' in visitor.get("/privacy/demo-tirana").text


def test_an_unknown_clinic_has_no_notice(visitor):
    for slug in ("nope", "DEMO-TIRANA", "a" * 300):
        assert visitor.get(f"/privacy/{slug}").status_code == 404


def test_the_notice_shows_no_desk_navigation_even_when_signed_in(sign_in):
    page = sign_in("desk.tirana").get("/privacy/demo-tirana?lang=it").text
    assert "Sign out" not in page and "Price folder" not in page and "Activity" not in page
    assert "Made-up patients only" not in page


# ---- the upload page ------------------------------------------------------------------------


def make_link(db, phone=PHONE, say_first=True):
    if say_first:
        say(db, "Buongiorno", phone)
    case = case_of(db, phone)
    with db:
        address = links.make(db, case)
    return address.rsplit("/", 1)[1], case


def upload(visitor, token, pictures=(PNG,), consent=True, **kwargs):
    files = [("pictures", (f"x{n}.png", data, "image/png")) for n, data in enumerate(pictures)]
    return visitor.post(
        f"/u/{token}", data={"consent": "1"} if consent else {}, files=files, **kwargs
    )


def test_the_upload_page_shows_the_clinic_and_nothing_from_the_case(visitor, db):
    token, case = make_link(db)
    with db:
        db.execute("UPDATE cases SET name = 'Demo Segreto Rossi' WHERE id = ?", (case["id"],))
    say(db, "vorrei un impianto")
    hook.process(db, hook.payload_for(TIRANA, hook.image_message(PHONE, "demo_xray_panoramic")))
    page = visitor.get(f"/u/{token}")
    assert page.status_code == 200 and 'lang="it"' in page.text
    text = page.text
    assert "Demo Dental Tirana" in text
    assert 'accept="image/jpeg,image/png"' in text and "multiple" in text
    assert 'name="consent"' in text and "required" in text
    assert "/privacy/demo-tirana?lang=it" in text
    for secret in ("Segreto", "Rossi", PHONE, "impianto", "Impianto", "panoramic", "stored", "1 "):
        assert secret not in text.split("<main")[1], secret
    assert "no-store" in page.headers["cache-control"]


def test_the_page_speaks_the_patients_language(visitor, db):
    token, _ = make_link(db, say_first=False) if False else (None, None)
    say(db, "Bonjour, je voudrais un devis")
    token, _ = make_link(db, say_first=False)
    assert "Envoi sécurisé" in visitor.get(f"/u/{token}").text


def test_there_is_no_checkbox_when_consent_is_already_there(visitor, db):
    token, case = make_link(db)
    with db:
        db.execute("UPDATE cases SET consent_at = '2026-12-28T10:00:00+01:00'")
    assert 'name="consent"' not in visitor.get(f"/u/{token}").text


def test_every_dead_link_shows_the_same_page_in_three_languages(visitor, db, monkeypatch):
    token, case = make_link(db)
    pages = {"unknown": visitor.get("/u/not-a-token")}
    with db:
        db.execute("UPDATE upload_links SET revoked = 1")
    pages["withdrawn"] = visitor.get(f"/u/{token}")
    with db:
        db.execute("UPDATE upload_links SET revoked = 0")
    monkeypatch.setenv("DENTDESK_TODAY", "2027-01-20")
    pages["expired"] = visitor.get(f"/u/{token}")
    monkeypatch.setenv("DENTDESK_TODAY", "2026-12-28")
    with db:
        db.execute("UPDATE cases SET stage = 'closed'")
    pages["closed"] = visitor.get(f"/u/{token}")
    assert visitor.get(f"/u/{token}").status_code == 404
    bodies = {name: page.text for name, page in pages.items()}
    assert {page.status_code for page in pages.values()} == {404}
    assert len(set(bodies.values())) == 1
    text = bodies["unknown"]
    assert "Questo link non funziona più" in text
    assert "Ce lien ne fonctionne plus" in text
    assert "This link no longer works" in text
    assert "Demo Dental" not in text


def test_a_link_stops_when_the_case_is_gone(visitor, db):
    token, case = make_link(db)
    with db:
        db.execute("DELETE FROM cases WHERE id = ?", (case["id"],))
    assert visitor.get(f"/u/{token}").status_code == 404
    assert db.execute("SELECT COUNT(*) FROM upload_links").fetchone()[0] == 0


def test_the_database_keeps_only_the_hash_of_the_link(db):
    token, _ = make_link(db)
    row = db.execute("SELECT * FROM upload_links").fetchone()
    assert token not in row["token_hash"] and len(token) >= 43
    assert row["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert row["expires_at"][:10] == "2027-01-11"


def test_a_new_link_withdraws_the_older_ones(db):
    first, case = make_link(db)
    with db:
        links.make(db, case)
    assert links.lookup(db, first) is None
    assert links.state(db, case["id"]) is not None


def test_uploading_stores_the_pictures_and_lets_the_bot_react(visitor, db):
    token, case = make_link(db)
    answer = upload(visitor, token, [PNG, JPEG])
    assert (answer.status_code, answer.headers["location"]) == (303, f"/u/{token}?done=1")
    files = db.execute("SELECT * FROM files ORDER BY id").fetchall()
    assert [f["source"] for f in files] == ["link", "link"]
    assert [f["media_type"] for f in files] == ["image/png", "image/jpeg"]
    message = db.execute(
        "SELECT * FROM messages WHERE id = ?", (files[0]["message_id"],)
    ).fetchone()
    assert (
        message["text"] == "[X-ray sent through the private link]" and message["direction"] == "in"
    )
    assert files[0]["message_id"] == files[1]["message_id"]
    after = case_of(db)
    assert after["consent_source"] == "upload" and after["stage"] == "collecting"
    assert db.execute("SELECT uploads FROM upload_links").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM activity WHERE action = 'consent'").fetchone()[0] == 1
    assert "dentista" in last_draft(db)["text"]
    assert delivered(db) == []
    done = visitor.get(f"/u/{token}?done=1")
    assert "Grazie! Le immagini sono arrivate" in done.text


def test_without_consent_nothing_is_stored(visitor, db):
    token, _ = make_link(db)
    answer = upload(visitor, token, consent=False)
    assert answer.status_code == 400 and "consenso" in answer.text
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    assert case_of(db)["consent_at"] is None


def test_a_picture_has_to_be_chosen(visitor, db):
    token, _ = make_link(db)
    assert upload(visitor, token, pictures=[]).status_code == 400


def test_a_bad_picture_is_explained_and_the_good_ones_are_kept(visitor, db):
    token, _ = make_link(db)
    answer = upload(visitor, token, [b"%PDF not a picture", PNG, b"x" * 20])
    assert answer.status_code == 200
    text = html.unescape(answer.text)
    assert "L'immagine 1 non è un JPEG o un PNG valido" in text
    assert "L'immagine 3" in text and "Le altre immagini sono arrivate" in text
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1


def test_only_bad_pictures_give_an_error_and_no_message(visitor, db):
    token, _ = make_link(db)
    answer = upload(visitor, token, [b"nonsense"])
    assert answer.status_code == 400
    assert db.execute("SELECT COUNT(*) FROM messages WHERE direction = 'in'").fetchone()[0] == 1
    assert db.execute("SELECT uploads FROM upload_links").fetchone()[0] == 0


def test_a_link_takes_at_most_ten_pictures(visitor, db):
    token, _ = make_link(db)
    answer = upload(visitor, token, [PNG] * 12)
    assert answer.status_code == 200 and "L'immagine 11" in html.unescape(answer.text)
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 10
    again = upload(visitor, token, [PNG])
    assert again.status_code == 400
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 10
    assert db.execute("SELECT uploads FROM upload_links").fetchone()[0] == 10
    assert links.state(db, case_of(db)["id"]) is None  # a full link is not "working" any more


def test_a_dead_link_takes_nothing(visitor, db):
    token, case = make_link(db)
    with db:
        links.withdraw(db, case["id"])
    assert upload(visitor, token).status_code == 404
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0


def test_a_too_large_upload_is_refused_before_it_is_read(visitor, db, monkeypatch):
    token, _ = make_link(db)
    answer = visitor.post(
        f"/u/{token}",
        content=b"x",
        headers={
            "content-length": str(public_routes.MAX_BODY_BYTES + 1),
            "content-type": "text/plain",
        },
    )
    assert answer.status_code == 413 and "troppo grande" in answer.text


def test_a_lying_content_length_is_caught_while_reading(visitor, db, monkeypatch):
    token, _ = make_link(db)
    monkeypatch.setattr(public_routes, "MAX_BODY_BYTES", 2000)
    answer = visitor.post(
        f"/u/{token}",
        data={"consent": "1"},
        files=[("pictures", ("a.png", PNG + b"0" * 5000, "image/png"))],
        headers={"content-length": "10"},
    )
    assert answer.status_code == 413
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0


def test_a_broken_form_is_a_clear_error_not_a_crash(visitor, db):
    token, _ = make_link(db)
    answer = visitor.post(
        f"/u/{token}",
        content=b"--x\r\nbroken",
        headers={"content-type": "multipart/form-data; boundary=x"},
    )
    assert answer.status_code == 400


def test_pictures_written_to_disk_are_removed_when_the_transaction_fails(visitor, db, monkeypatch):
    token, _ = make_link(db)
    real = storage.save
    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk problem")
        return real(*args, **kwargs)

    monkeypatch.setattr(storage, "save", second_fails)
    with pytest.raises(RuntimeError):
        upload(visitor, token, [PNG, PNG])
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    assert case_of(db)["consent_at"] is None  # the consent went back with everything else
    assert db.execute("SELECT uploads FROM upload_links").fetchone()[0] == 0
    folder = config.files_dir()
    assert not folder.exists() or list(folder.iterdir()) == []


def test_the_upload_needs_a_same_origin_post(visitor, db):
    token, _ = make_link(db)
    answer = visitor.post(
        f"/u/{token}", data={"consent": "1"}, headers={"origin": "http://evil.example"}
    )
    assert answer.status_code == 403


# ---- the simulator ----------------------------------------------------------------------------


def test_the_simulator_is_closed_when_it_is_off(sign_in, db):
    say(db, "Buongiorno")
    browser = sign_in("desk.tirana")
    for path in ("/simulator", "/simulator/1"):
        assert browser.get(path).status_code == 404
    for path, data in (
        ("/simulator/new", {"phone": "390000000009", "text": "x"}),
        ("/simulator/1/text", {"text": "x"}),
        ("/simulator/1/picture", {"media": "demo_xray_panoramic"}),
    ):
        assert browser.post(path, data=data).status_code == 404
    assert len(messages(db)) == 1


def test_the_simulator_needs_a_sign_in(visitor, monkeypatch):
    monkeypatch.setenv("DENTDESK_SIMULATOR", "1")
    for path in ("/simulator", "/simulator/1"):
        assert visitor.get(path).headers["location"] == "/login"


def test_one_patient_through_the_simulator(sign_in, db, monkeypatch):
    monkeypatch.setenv("DENTDESK_SIMULATOR", "1")
    desk = sign_in("desk.tirana")
    assert "Patient's phone" in desk.get("/simulator").text
    started = desk.post("/simulator/new", data={"phone": "39 000 000 077", "text": "Buongiorno"})
    assert started.status_code == 303
    where = started.headers["location"]
    case_id = int(where.rsplit("/", 1)[1])
    page = desk.get(where).text
    assert "Buongiorno" in page and "Phone 39000000077" in page
    # Nothing has reached the phone: the greeting is a draft.
    assert "Siamo Demo Dental Tirana" not in page
    assert "http://127.0.0.1:8050/privacy" not in page
    approve(db, phone="39000000077")
    page = desk.get(where).text
    assert "Siamo Demo Dental Tirana" in page
    assert re.search(r'<a href="http://127\.0\.0\.1:8050/privacy/demo-tirana\?lang=it"', page)
    desk.post(f"/simulator/{case_id}/text", data={"text": "Sì, vorrei un impianto"})
    assert case_of(db, "39000000077")["consent_at"] is not None
    assert "450 €" in desk.get(where).text  # the price answer reached the phone by itself
    desk.post(f"/simulator/{case_id}/picture", data={"media": "demo_xray_panoramic"})
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
    assert "picture(s) sent" in desk.get(where).text
    desk.post(f"/simulator/{case_id}/picture", data={"media": "../../etc/passwd"})
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1


def test_the_simulator_shows_what_is_in_deliveries_and_nothing_else(sign_in, db, monkeypatch):
    monkeypatch.setenv("DENTDESK_SIMULATOR", "1")
    say(db, "quanto costa una corona?")
    desk = sign_in("desk.tirana")
    case_id = case_of(db)["id"]
    page = desk.get(f"/simulator/{case_id}").text
    assert delivered(db)[0].splitlines()[0] in page
    assert "Buongiorno e grazie" not in page  # the draft waits for a person


def test_html_from_patients_is_escaped_in_the_simulator(sign_in, db, monkeypatch):
    monkeypatch.setenv("DENTDESK_SIMULATOR", "1")
    say(db, "<script>alert(1)</script> <img src=x onerror=alert(2)>")
    with db:
        db.execute("UPDATE cases SET name = '<b>Mallory</b>'")
    desk = sign_in("desk.tirana")
    list_page = desk.get("/simulator").text
    case_page = desk.get(f"/simulator/{case_of(db)['id']}").text
    assert "<script>alert" not in case_page and "&lt;script&gt;alert(1)" in case_page
    assert "<img src=x" not in case_page
    assert "<b>Mallory" not in list_page and "&lt;b&gt;Mallory" in list_page


def test_only_addresses_of_this_app_are_links(sign_in, db, monkeypatch):
    monkeypatch.setenv("DENTDESK_SIMULATOR", "1")
    say(db, "Buongiorno")
    approve(
        db,
        "Guardi http://127.0.0.1:8050/u/abc, poi https://evil.example/x e http://127.0.0.1:8050.evil.test/",
    )
    page = sign_in("desk.tirana").get(f"/simulator/{case_of(db)['id']}").text
    assert '<a href="http://127.0.0.1:8050/u/abc">' in page
    assert 'href="https://evil.example' not in page
    assert 'href="http://127.0.0.1:8050.evil' not in page


def test_a_clinic_sees_only_its_own_phones(sign_in, db, monkeypatch):
    monkeypatch.setenv("DENTDESK_SIMULATOR", "1")
    say(db, "Buongiorno")
    foreign = case_of(db)["id"]
    other = sign_in("desk.durres")
    assert other.get(f"/simulator/{foreign}").status_code == 404
    assert other.post(f"/simulator/{foreign}/text", data={"text": "hi"}).status_code == 404
    assert (
        other.post(
            f"/simulator/{foreign}/picture", data={"media": "demo_xray_panoramic"}
        ).status_code
        == 404
    )
    assert PHONE not in other.get("/simulator").text
    assert len(messages(db)) == 1


def test_a_bad_phone_number_is_refused(sign_in, db, monkeypatch):
    monkeypatch.setenv("DENTDESK_SIMULATOR", "1")
    answer = sign_in("desk.tirana").post("/simulator/new", data={"phone": "abc", "text": "hi"})
    assert answer.status_code == 400 and "digits only" in answer.text


def test_the_demo_pictures_are_small_and_real_pngs():
    folder = config.media_dir()
    found = sorted(folder.glob("*.png"))
    assert len(found) >= 2
    for path in found:
        data = path.read_bytes()
        assert len(data) < 100_000 and storage.media_type(data) == "image/png"


def test_the_notice_says_how_x_rays_travel(db, visitor):
    assert "non passa da WhatsApp" in visitor.get("/privacy/demo-tirana?lang=it").text
    with db:
        db.execute("UPDATE clinics SET xray_by = 'chat'")
    page = visitor.get("/privacy/demo-tirana?lang=it").text
    assert "non passa da WhatsApp" not in page and "passano da WhatsApp" in page
    assert "{" not in page
