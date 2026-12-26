"""Quote forms on the case page. The page itself belongs to the desk part: a refused form shows
it again with the problem at the top."""

import sqlite3

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from .. import auth, cases
from ..auth import User
from ..db import begin, get_db
from . import quotes

router = APIRouter()


def _refused(request: Request, db: sqlite3.Connection, user: User, case_id: int, text: str):
    from ..desk import case_routes  # the case page; built by the desk part

    return case_routes.show(request, db, user, case_id, error=text, status=409)


def _done(case_id: int, key: str) -> RedirectResponse:
    return RedirectResponse(f"/cases/{case_id}?done={key}#quote", status_code=303)


@router.post("/cases/{case_id}/quote/start")
def start(
    request: Request,
    case_id: int,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    with db:
        begin(db)
        made = quotes.draft_from_wishes(db, case)
    if made is None:
        return _refused(request, db, user, case_id, "This case already has a quote.")
    return _done(case_id, "saved")


@router.post("/cases/{case_id}/quote/save")
def save(
    request: Request,
    case_id: int,
    quote_id: int = Form(),
    note: str = Form("", max_length=2000),
    valid_until: str = Form("", max_length=20),
    description: list[str] = Form(default=[]),
    quantity: list[str] = Form(default=[]),
    price: list[str] = Form(default=[]),
    remove: list[int] = Form(default=[]),
    folder_price: str = Form("", max_length=20),
    folder_quantity: str = Form("", max_length=5),
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    size = max(len(description), len(quantity), len(price))
    rows = [
        (
            description[i] if i < len(description) else "",
            quantity[i] if i < len(quantity) else "",
            price[i] if i < len(price) else "",
        )
        for i in range(size)
    ]
    try:
        with db:
            begin(db)
            quotes.save(
                db,
                case,
                quote_id,
                note=note,
                valid_until=valid_until,
                rows=rows,
                remove=set(remove),
                folder_price=int(folder_price) if folder_price.isdecimal() else None,
                folder_quantity=folder_quantity,
            )
    except quotes.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "saved")


@router.post("/cases/{case_id}/quote/new-version")
def new_version(
    request: Request,
    case_id: int,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            begin(db)
            quotes.new_version(db, case)
    except quotes.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "saved")


@router.post("/cases/{case_id}/quote/approve")
def approve(
    request: Request,
    case_id: int,
    quote_id: int = Form(),
    fingerprint: str = Form(max_length=64),
    user: User = Depends(auth.dentist_only),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            begin(db)
            quotes.approve(db, user, case, quote_id, fingerprint)
    except quotes.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "sent")
