"""Every route: closed without a sign-in, and a 404 for another clinic's patient."""

import re

import pytest
from fastapi.routing import APIRoute

from conftest import JPEG, make_case
from dentdesk import app as app_module
from dentdesk import cases, storage
from test_desk_support import draft, fake_links, quick_passwords  # noqa: F401

FORM = {
    "seen": "1", "text": "x", "action": "approve", "name": "Changed", "language": "en",
    "stage": "closed", "travel_text": "", "confirm": "1",
}  # fmt: skip

# (method, path with {case} {file} {message} {rule}, form data). All the desk routes with an ID.
ROUTES = [
    ("GET", "/cases/{case}", None),
    ("GET", "/cases/{case}/export", None),
    ("GET", "/cases/{case}/delete", None),
    ("GET", "/files/{file}", None),
    ("GET", "/files/{file}/small", None),
    ("POST", "/cases/{case}/handled", FORM),
    ("POST", "/cases/{case}/drafts/{message}", FORM),
    ("POST", "/cases/{case}/write", FORM),
    ("POST", "/cases/{case}/details", FORM),
    ("POST", "/cases/{case}/wishes", {}),
    ("POST", "/cases/{case}/quote/start", {}),
    ("POST", "/cases/{case}/consent", {"action": "give"}),
    ("POST", "/cases/{case}/link/make", {}),
    ("POST", "/cases/{case}/link/withdraw", {}),
    ("POST", "/cases/{case}/delete", FORM),
    ("POST", "/settings/aftercare/{rule}", {"action": "delete"}),
]


def all_routes(routes, prefix=""):
    """Every route with its full path. Included routers are nested one level each."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
        elif hasattr(route, "original_router"):
            yield from all_routes(
                route.original_router.routes, prefix + route.include_context.prefix
            )


@pytest.mark.parametrize(("method", "path", "data"), ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
def test_another_clinics_patient_is_a_404_on_every_route(
    db, sign_in, monkeypatch, method, path, data
):
    fake_links(monkeypatch)
    case = make_case(db, name="Demo Solo Tirana")
    message = draft(db, case, "Bozza riservata")
    with db:
        file_id = storage.save(db, case, JPEG, "chat")
    rule = db.execute(
        "SELECT id FROM aftercare_rules WHERE clinic_id = ?", (case["clinic_id"],)
    ).fetchone()[0]
    url = path.format(case=case["id"], file=file_id, message=message, rule=rule)
    browser = sign_in("dentist.durres")  # a dentist, so that nothing is refused for the role
    answer = browser.request(method, url, data=data)
    assert answer.status_code == 404, answer.text[:200]
    assert "Demo Solo Tirana" not in answer.text and "Bozza riservata" not in answer.text
    # And nothing happened to the patient.
    assert cases.get(db, case["clinic_id"], case["id"])["stage"] == "new"
    assert (
        db.execute("SELECT status FROM messages WHERE id = ?", (message,)).fetchone()[0] == "draft"
    )
    assert (
        db.execute("SELECT COUNT(*) FROM aftercare_rules WHERE id = ?", (rule,)).fetchone()[0] == 1
    )


def test_every_desk_route_with_an_id_is_in_the_list_above():
    listed = {path for _, path, _ in ROUTES}
    app = app_module.create_app()
    for full, route in all_routes(app.routes):
        if route.endpoint.__module__.startswith("dentdesk.desk"):
            if "{" in full:
                shape = re.sub(r"\{(case_id)\}", "{case}", full)
                shape = re.sub(r"\{file_id\}", "{file}", shape)
                shape = re.sub(r"\{message_id\}", "{message}", shape)
                shape = re.sub(r"\{rule_id\}", "{rule}", shape)
                assert shape in listed, full


def test_no_route_opens_without_a_sign_in(app, visitor):
    """Walk the real route table: everything but the public prefixes sends a visitor to /login."""
    checked = 0
    for full, route in all_routes(app.routes):
        path = re.sub(r"\{[^}]+\}", "1", full)
        if path in app_module.PUBLIC_PATHS or path.startswith(app_module.PUBLIC_PREFIXES):
            continue
        for method in route.methods - {"HEAD", "OPTIONS"}:
            answer = visitor.request(method, path, data={} if method != "GET" else None)
            assert (answer.status_code, answer.headers.get("location")) == (303, "/login"), (
                method,
                path,
            )
            checked += 1
    assert checked >= 20


def test_the_desk_cannot_use_dentist_only_routes(db, sign_in):
    browser = sign_in("desk.tirana")
    assert browser.get("/activity").status_code == 403
    assert browser.post("/settings", data={}).status_code == 403
