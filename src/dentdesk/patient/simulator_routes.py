"""The patient's phone, for demos and tests. Only when DENTDESK_SIMULATOR=1; otherwise every
address here answers 404. It builds real webhook payloads and sends them through `process`, so
what happens is what WhatsApp would cause. It shows exactly what reached the phone: the rows of
`deliveries`, nothing else the desk can see."""

import re
import sqlite3
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import auth, cases, config
from ..db import get_db
from ..web.render import page
from . import webhook_routes


def _switched_on() -> None:
    if not config.simulator_on():
        raise HTTPException(status_code=404, detail="There is no such page.")


router = APIRouter(prefix="/simulator", dependencies=[Depends(_switched_on)])


def linkify(text: str) -> list[tuple[str, str | None]]:
    """The text in pieces: (words, None) or (address, address). Only addresses of this app are
    links. The template escapes every piece."""
    pattern = re.compile(re.escape(config.base_url()) + r"/[^\s]*")
    pieces: list[tuple[str, str | None]] = []
    position = 0
    for found in pattern.finditer(text):
        address = found.group().rstrip(".,;:!?)»\"'")
        if not address.startswith(config.base_url() + "/"):
            continue
        pieces.append((text[position : found.start()], None))
        pieces.append((address, address))
        position = found.start() + len(address)
    pieces.append((text[position:], None))
    return [piece for piece in pieces if piece[0]]


def _pictures() -> list[str]:
    folder = config.media_dir()
    if not folder.is_dir():
        return []
    names = {
        path.stem
        for path in folder.iterdir()
        if path.suffix in (".png", ".jpg") and webhook_routes.MEDIA_ID.fullmatch(path.stem)
    }
    return sorted(names)


def _send(db: sqlite3.Connection, user: auth.User, message: dict) -> int:
    clinic = cases.clinic(db, user.clinic_id)
    return webhook_routes.process(db, webhook_routes.payload_for(clinic["wa_number_id"], message))


def _phone(raw: str) -> str | None:
    digits = re.sub(r"[\s+()-]", "", raw)
    return digits if digits.isascii() and digits.isdigit() and 5 <= len(digits) <= 20 else None


@router.get("")
def start(request: Request, user: auth.User = Depends(auth.current_user), db=Depends(get_db)):
    patients = db.execute(
        """SELECT id, phone, name, stage FROM cases WHERE clinic_id = ? ORDER BY id DESC""",
        (user.clinic_id,),
    ).fetchall()
    return page(request, "patient/simulator.html", patients=patients)


@router.post("/new")
def new_patient(
    request: Request,
    phone: str = Form(max_length=40),
    text: str = Form("", max_length=4000),
    user: auth.User = Depends(auth.current_user),
    db: sqlite3.Connection = Depends(get_db),
):
    digits = _phone(phone)
    if digits is None or not text.strip():
        patients = db.execute(
            "SELECT id, phone, name, stage FROM cases WHERE clinic_id = ? ORDER BY id DESC",
            (user.clinic_id,),
        ).fetchall()
        error = "Write the phone number as digits only (5 to 20), and a first message."
        return page(
            request,
            "patient/simulator.html",
            status_code=400,
            error=error,
            patients=patients,
            phone=phone,
            text=text,
        )
    _send(db, user, webhook_routes.text_message(digits, text))
    row = db.execute(
        "SELECT id FROM cases WHERE clinic_id = ? AND phone = ?", (user.clinic_id, digits)
    ).fetchone()
    return RedirectResponse(f"/simulator/{row['id']}" if row else "/simulator", status_code=303)


@router.get("/{case_id}")
def phone_of(
    request: Request,
    case_id: int,
    user: auth.User = Depends(auth.current_user),
    db: sqlite3.Connection = Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    items = []
    for row in db.execute(
        """SELECT m.id, m.text, m.created_at AS at,
                  (SELECT COUNT(*) FROM files f WHERE f.message_id = m.id) AS pictures
           FROM messages m WHERE m.case_id = ? AND m.direction = 'in'""",
        (case_id,),
    ):
        items.append(
            {"mine": True, "id": row["id"], "at": row["at"], "pieces": linkify(row["text"])}
            | {"pictures": row["pictures"]}
        )
    for row in db.execute(
        "SELECT message_id AS id, text, sent_at AS at FROM deliveries WHERE case_id = ?",
        (case_id,),
    ):
        items.append(
            {"mine": False, "id": row["id"], "at": row["at"], "pieces": linkify(row["text"])}
            | {"pictures": 0}
        )
    items.sort(key=lambda item: (datetime.fromisoformat(item["at"]), item["id"]))
    return page(
        request, "patient/simulator_case.html", case=case, items=items, pictures=_pictures()
    )


@router.post("/{case_id}/text")
def write(
    case_id: int,
    text: str = Form(max_length=4000),
    user: auth.User = Depends(auth.current_user),
    db: sqlite3.Connection = Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    if text.strip():
        _send(db, user, webhook_routes.text_message(case["phone"], text))
    return RedirectResponse(f"/simulator/{case_id}", status_code=303)


@router.post("/{case_id}/picture")
def send_picture(
    case_id: int,
    media: str = Form(max_length=100),
    user: auth.User = Depends(auth.current_user),
    db: sqlite3.Connection = Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    if media in _pictures():
        _send(db, user, webhook_routes.image_message(case["phone"], media))
    return RedirectResponse(f"/simulator/{case_id}", status_code=303)
