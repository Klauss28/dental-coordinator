"""The case page and everything a person does on it."""

import sqlite3
from datetime import timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import audit, auth, cases, config, outbox
from ..clinic import plan, quotes, reminders
from ..db import get_db
from ..patient import links
from ..web.render import page
from . import file_routes, patient_data
from .common import STALE, begin, last_in_id, parse_time, patient_label

router = APIRouter()
router.include_router(file_routes.router)
router.include_router(patient_data.router)

KIND_WORDS = {
    "chat": "Reply",
    "price": "Price answer",
    "quote": "Quote",
    "visits": "Visit dates",
    "reminder": "Aftercare reminder",
}
CONSENT_WORDS = {
    "chat": "in the chat",
    "upload": "on the private upload page",
    "desk": "recorded by hand at the desk",
}
# What the patient is told with the new link, in their language.
LINK_TEXT = {
    "it": (
        "Buongiorno, ecco il link privato per inviare la radiografia alla clinica. Non passa da "
        "WhatsApp e funziona solo per Lei: {url}"
    ),
    "fr": (
        "Bonjour, voici le lien privé pour envoyer votre radiographie à la clinique. Il ne passe "
        "pas par WhatsApp et ne fonctionne que pour vous : {url}"
    ),
    "en": (
        "Hello, here is your private link to send your X-ray to the clinic. It does not go "
        "through WhatsApp and works only for you: {url}"
    ),
}
RECENT_MESSAGES = 30


def _who(message: sqlite3.Row) -> str:
    if message["direction"] == "in":
        return "The patient"
    if message["status"] == "discarded":
        return "Discarded draft"
    if message["status"] == "draft":
        return "Waiting for approval"
    if message["kind"] == "price" and message["approved_by"] is None:
        return "Sent from the price folder, no person needed"
    wrote = "Written by the app" if message["author"] == "bot" else "Written by the desk"
    return f"{wrote}. Approved by {message['approver']}"


def show(
    request: Request,
    db: sqlite3.Connection,
    user: auth.User,
    case_id: int,
    error: str | None = None,
    status: int = 200,
    typed: dict | None = None,
):
    """The case page. Other routes call this when a form is refused: `typed` holds what the
    person had typed, so it is not lost."""
    case = cases.get(db, user.clinic_id, case_id)
    typed = typed or {}
    messages = []
    for row in db.execute(
        """SELECT m.*, u.name AS approver FROM messages m
           LEFT JOIN users u ON u.id = m.approved_by
           WHERE m.case_id = ? AND m.clinic_id = ? ORDER BY m.id""",
        (case_id, case["clinic_id"]),
    ):
        message = dict(row)
        message["who"] = _who(row)
        message["kind_word"] = KIND_WORDS[row["kind"]]
        message["at"] = row["sent_at"] if row["status"] == "sent" else row["created_at"]
        messages.append(message)
    drafts = [m for m in messages if m["status"] == "draft"]
    for draft in drafts:
        draft["value"] = typed.get(f"draft{draft['id']}", draft["text"])
    discarded = [m for m in messages if m["status"] == "discarded"]
    talk = [m for m in messages if m["status"] in ("received", "sent")]
    earlier = talk[:-RECENT_MESSAGES] if len(talk) > RECENT_MESSAGES else []
    recent = talk[len(earlier) :]

    pictures = db.execute(
        "SELECT * FROM files WHERE case_id = ? AND clinic_id = ? ORDER BY id",
        (case_id, case["clinic_id"]),
    ).fetchall()
    wishes = {
        row["price_id"]: row["quantity"]
        for row in db.execute("SELECT price_id, quantity FROM wishes WHERE case_id = ?", (case_id,))
    }
    price_rows = db.execute(
        """SELECT id, name_en, unit FROM prices WHERE clinic_id = ?
           AND (archived = 0 OR id IN (SELECT price_id FROM wishes WHERE case_id = ?))
           ORDER BY name_en""",
        (case["clinic_id"], case_id),
    ).fetchall()
    price_list = [
        {
            "id": row["id"],
            "name": row["name_en"],
            "unit": row["unit"],
            "wanted": row["id"] in wishes,
            "quantity": "" if wishes.get(row["id"]) is None else wishes[row["id"]],
        }
        for row in price_rows
    ]
    for entry in price_list:
        if typed.get("wishes_typed"):
            entry["wanted"] = entry["id"] in typed["wanted"]
            entry["quantity"] = typed["quantities"].get(entry["id"], "")

    silent_for = None
    if case["last_in_at"]:
        silent_for = config.now() - parse_time(case["last_in_at"])
    detail = {
        "name": typed.get("name", case["name"]),
        "language": typed.get("language", case["language"]),
        "stage": typed.get("stage", case["stage"]),
        "travel_text": typed.get("travel_text", case["travel_text"]),
    }
    return page(
        request,
        "desk/case.html",
        status_code=status,
        error=error,
        case=case,
        title=patient_label(case),
        detail=detail,
        seen=last_in_id(db, case_id),
        drafts=drafts,
        discarded=discarded,
        earlier=earlier,
        recent=recent,
        write_value=typed.get("write", ""),
        pictures=pictures,
        price_list=price_list,
        late=silent_for is not None and silent_for > timedelta(hours=24),
        has_quote=db.execute("SELECT 1 FROM quotes WHERE case_id = ?", (case_id,)).fetchone()
        is not None,
        consent_words=CONSENT_WORDS.get(case["consent_source"], ""),
        link=links.state(db, case_id),
        quote=quotes.panel(db, case),
        plan=plan.panel(db, case),
        aftercare=reminders.panel(db, case),
    )


def _back(case_id: int, done: str, anchor: str = "") -> RedirectResponse:
    return RedirectResponse(f"/cases/{case_id}?done={done}{anchor}", status_code=303)


@router.get("/cases/{case_id}", response_class=HTMLResponse)
def case_page(
    request: Request,
    case_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    cases.get(db, user.clinic_id, case_id)
    with db:
        audit.record(db, user.clinic_id, user.id, "open_case", case_id)
    return show(request, db, user, case_id)


@router.post("/cases/{case_id}/handled")
def handled(
    request: Request,
    case_id: int,
    seen: int = Form(0),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    cases.get(db, user.clinic_id, case_id)
    with db:
        begin(db)
        if seen != last_in_id(db, case_id):
            return show(request, db, user, case_id, error=STALE, status=409)
        cases.unflag(db, case_id)
        audit.record(db, user.clinic_id, user.id, "edit_case", case_id)
    return _back(case_id, "saved")


@router.post("/cases/{case_id}/drafts/{message_id}")
def draft_action(
    request: Request,
    case_id: int,
    message_id: int,
    action: str = Form(max_length=20),
    text: str = Form("", max_length=20000),
    seen: int = Form(0),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    cases.get(db, user.clinic_id, case_id)
    if action not in ("approve", "save", "discard"):
        return show(
            request, db, user, case_id, error="Choose what to do with the draft.", status=400
        )
    try:
        with db:
            begin(db)
            if action == "discard":
                outbox.discard(db, user, case_id, message_id)
                done = "discarded"
            elif action == "save":
                outbox.edit_draft(db, case_id, message_id, text)
                done = "saved"
            else:
                if seen != last_in_id(db, case_id):
                    raise outbox.NotAllowed(STALE)
                outbox.approve_and_send(db, user, case_id, message_id, text)
                done = "sent"
    except outbox.NotAllowed as refused:
        return show(
            request,
            db,
            user,
            case_id,
            error=str(refused),
            status=409,
            typed={f"draft{message_id}": text},
        )
    return _back(case_id, done, "#drafts" if done == "saved" else "")


@router.post("/cases/{case_id}/write")
def write(
    request: Request,
    case_id: int,
    text: str = Form("", max_length=20000),
    seen: int = Form(0),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    """A message written by a person goes out at once: writing it is the approval."""
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            begin(db)
            if seen != last_in_id(db, case_id):
                raise outbox.NotAllowed(STALE)
            message_id = outbox.add_draft(db, case, text, author="person")
            outbox.approve_and_send(db, user, case_id, message_id)
            outbox.drop_old_replies(db, case_id)
    except outbox.NotAllowed as refused:
        return show(
            request, db, user, case_id, error=str(refused), status=409, typed={"write": text}
        )
    return _back(case_id, "sent")


@router.post("/cases/{case_id}/details")
def details(
    request: Request,
    case_id: int,
    name: str = Form("", max_length=120),
    language: str = Form(max_length=5),
    stage: str = Form(max_length=20),
    travel_text: str = Form("", max_length=300),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    case = cases.get(db, user.clinic_id, case_id)
    typed = {"name": name, "language": language, "stage": stage, "travel_text": travel_text}
    if language not in cases.LANGUAGES or stage not in cases.STAGES:
        return show(
            request, db, user, case_id, error="Choose a language and a stage from the list.",
            status=400, typed=typed,
        )  # fmt: skip
    with db:
        begin(db)
        db.execute(
            "UPDATE cases SET name = ?, language = ?, travel_text = ? WHERE id = ?",
            (name.strip(), language, travel_text.strip(), case_id),
        )
        if stage != case["stage"]:
            cases.set_stage(db, case_id, stage)
            if stage == "closed":
                links.withdraw(db, case_id)  # a closed case takes no more pictures
        audit.record(db, user.clinic_id, user.id, "edit_case", case_id)
    return _back(case_id, "saved", "#details")


@router.post("/cases/{case_id}/wishes")
def change_wishes(
    request: Request,
    case_id: int,
    price_id: list[int] = Form([]),
    qty: list[str] = Form([]),
    want: list[int] = Form([]),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    """The whole list at once: every row of the price folder, with a tick and a quantity."""
    cases.get(db, user.clinic_id, case_id)
    quantities = dict(zip(price_id, qty + [""] * len(price_id), strict=False))
    typed = {"wishes_typed": True, "wanted": set(want), "quantities": quantities}
    chosen: dict[int, int | None] = {}
    for one in want:
        raw = quantities.get(one, "").strip()
        if raw and not (raw.isdigit() and 1 <= int(raw) <= 32):
            return show(
                request, db, user, case_id, error="A quantity is a number from 1 to 32.",
                status=400, typed=typed,
            )  # fmt: skip
        chosen[one] = int(raw) if raw else None
    with db:
        begin(db)
        known = {
            row["id"]
            for row in db.execute("SELECT id FROM prices WHERE clinic_id = ?", (user.clinic_id,))
        }
        if not set(chosen) <= known:
            return show(request, db, user, case_id, error="Unknown price entry.", status=400)
        db.execute("DELETE FROM wishes WHERE case_id = ?", (case_id,))
        db.executemany(
            "INSERT INTO wishes (case_id, clinic_id, price_id, quantity) VALUES (?, ?, ?, ?)",
            [(case_id, user.clinic_id, one, quantity) for one, quantity in chosen.items()],
        )
        audit.record(db, user.clinic_id, user.id, "edit_case", case_id)
    return _back(case_id, "saved", "#details")


@router.post("/cases/{case_id}/quote/start")
def start_quote(
    case_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    case = cases.get(db, user.clinic_id, case_id)
    with db:
        quotes.draft_from_wishes(db, case)
    return _back(case_id, "drafted", "#quote")


@router.post("/cases/{case_id}/consent")
def consent(
    request: Request,
    case_id: int,
    action: str = Form(max_length=10),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    cases.get(db, user.clinic_id, case_id)
    if action not in ("give", "remove"):
        return show(request, db, user, case_id, error="Choose give or remove.", status=400)
    with db:
        if action == "give":
            cases.give_consent(db, case_id, "desk")
        else:
            cases.remove_consent(db, case_id)
        audit.record(db, user.clinic_id, user.id, "consent", case_id)
    return _back(case_id, "saved", "#privacy")


@router.post("/cases/{case_id}/link/make")
def make_link(
    case_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    """A new link replaces the old ones. The patient gets it when a person approves the draft."""
    case = cases.get(db, user.clinic_id, case_id)
    with db:
        address = links.make(db, case)
        outbox.add_draft(
            db,
            case,
            LINK_TEXT[case["language"]].format(url=address),
            author="person",
            note="Contains the private upload link.",
        )
        audit.record(db, user.clinic_id, user.id, "make_link", case_id)
    return _back(case_id, "link", "#drafts")


@router.post("/cases/{case_id}/link/withdraw")
def withdraw_link(
    case_id: int,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    cases.get(db, user.clinic_id, case_id)
    with db:
        links.withdraw(db, case_id)
        audit.record(db, user.clinic_id, user.id, "withdraw_link", case_id)
    return _back(case_id, "withdrawn", "#privacy")
