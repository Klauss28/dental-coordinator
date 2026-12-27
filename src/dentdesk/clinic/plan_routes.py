"""Trip, visits, the clinic's calendar page and the skip button of the aftercare panel. The case
page belongs to the desk part: a refused form shows it again with the problem at the top."""

import sqlite3

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import audit, auth, cases
from ..auth import User
from ..db import get_db
from ..web.render import page
from . import plan, reminders

router = APIRouter()


def _refused(request: Request, db: sqlite3.Connection, user: User, case_id: int, text: str):
    from ..desk import case_routes  # the case page; built by the desk part

    return case_routes.show(request, db, user, case_id, error=text, status=409)


def _done(case_id: int, key: str, section: str = "plan") -> RedirectResponse:
    return RedirectResponse(f"/cases/{case_id}?done={key}#{section}", status_code=303)


@router.post("/cases/{case_id}/trip")
def trip(
    request: Request,
    case_id: int,
    arrive_on: str = Form("", max_length=20),
    leave_on: str = Form("", max_length=20),
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            if plan.set_trip(db, case, arrive_on, leave_on):
                audit.record(db, user.clinic_id, user.id, "change_visits", case_id)
    except plan.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "saved")


@router.post("/cases/{case_id}/visits")
def add_visit(
    request: Request,
    case_id: int,
    day: str = Form("", max_length=20),
    at: str = Form("", max_length=10),
    minutes: str = Form("60", max_length=5),
    purpose: str = Form("", max_length=20),
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            plan.add_visit(db, case, day, at, minutes, purpose)
            audit.record(db, user.clinic_id, user.id, "change_visits", case_id)
    except plan.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "saved")


@router.post("/cases/{case_id}/visits/{visit_id}/move")
def move_visit(
    request: Request,
    case_id: int,
    visit_id: int,
    day: str = Form("", max_length=20),
    at: str = Form("", max_length=10),
    minutes: str = Form("60", max_length=5),
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            plan.move_visit(db, case, visit_id, day, at, minutes)
            audit.record(db, user.clinic_id, user.id, "change_visits", case_id)
    except plan.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "saved")


@router.post("/cases/{case_id}/visits/{visit_id}/cancel")
def cancel_visit(
    request: Request,
    case_id: int,
    visit_id: int,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            plan.cancel_visit(db, case, visit_id)
            audit.record(db, user.clinic_id, user.id, "change_visits", case_id)
    except plan.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "saved")


@router.post("/cases/{case_id}/visits/draft-message")
def draft_message(
    request: Request,
    case_id: int,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    try:
        with db:
            plan.draft_dates(db, case)
    except plan.Refused as error:
        return _refused(request, db, user, case_id, str(error))
    return _done(case_id, "drafted", "plan")


@router.post("/cases/{case_id}/reminders/{reminder_id}/skip")
def skip_reminder(
    request: Request,
    case_id: int,
    reminder_id: int,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    case = cases.get(db, user.clinic_id, case_id)
    with db:
        skipped = reminders.skip(db, case, reminder_id)
        if skipped:
            audit.record(db, user.clinic_id, user.id, "change_visits", case_id)
    if not skipped:
        return _refused(request, db, user, case_id, "That reminder is not waiting any more.")
    return _done(case_id, "saved", "reminders")


@router.get("/calendar", response_class=HTMLResponse)
def calendar_page(
    request: Request,
    past: int = 0,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
) -> HTMLResponse:
    return page(
        request,
        "clinic/calendar.html",
        days=plan.agenda(db, user.clinic_id, past=bool(past)),
        past=bool(past),
    )
