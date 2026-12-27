"""Settings for the clinic (only a dentist changes them) and the activity list."""

import re
import sqlite3

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.exceptions import HTTPException

from .. import audit, auth, cases
from ..clinic import reminders
from ..db import begin, get_db
from ..money import whole_number
from ..web.render import page
from .patient_data import past_retention

router = APIRouter()
PAGE_SIZE = 100
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _rules(db: sqlite3.Connection, clinic_id: int) -> list[dict]:
    rules = []
    for row in db.execute(
        "SELECT * FROM aftercare_rules WHERE clinic_id = ? ORDER BY days_after, id", (clinic_id,)
    ):
        rule = dict(row)
        rule["used"] = (
            db.execute("SELECT 1 FROM reminders WHERE rule_id = ?", (row["id"],)).fetchone()
            is not None
        )
        rules.append(rule)
    return rules


def _show(
    request: Request,
    db: sqlite3.Connection,
    user: auth.User,
    error: str | None = None,
    status: int = 200,
    typed: dict | None = None,
):
    clinic = cases.clinic(db, user.clinic_id)
    return page(
        request,
        "desk/settings.html",
        status_code=status,
        error=error,
        clinic=clinic,
        form=typed or {},
        rules=_rules(db, user.clinic_id),
        overdue=past_retention(db, user.clinic_id),
    )


@router.get("/settings", response_class=HTMLResponse)
def settings(
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    return _show(request, db, user)


@router.post("/settings")
def change_settings(
    request: Request,
    auto_prices: str = Form("", max_length=5),
    xray_by: str = Form(max_length=10),
    email: str = Form("", max_length=200),
    retention_months: str = Form(max_length=6),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.dentist_only),
):
    typed = {
        "auto_prices": bool(auto_prices),
        "xray_by": xray_by,
        "email": email,
        "retention_months": retention_months,
    }
    email = email.strip()
    if xray_by not in ("link", "chat"):
        return _show(request, db, user, "Choose how X-rays are asked for.", 400, typed)
    if not EMAIL.fullmatch(email):
        return _show(
            request,
            db,
            user,
            "Write a valid email address. The privacy notice names it.",
            400,
            typed,
        )
    months = whole_number(retention_months, 1, 240)
    if months is None:
        return _show(request, db, user, "Months are a number from 1 to 240.", 400, typed)
    with db:
        begin(db)
        db.execute(
            """UPDATE clinics SET auto_prices = ?, xray_by = ?, email = ?, retention_months = ?
               WHERE id = ?""",
            (int(bool(auto_prices)), xray_by, email, months, user.clinic_id),
        )
        audit.record(db, user.clinic_id, user.id, "settings")
    return RedirectResponse("/settings?done=saved", status_code=303)


def _rule_fields(days: str, it: str, fr: str, en: str) -> tuple | str:
    """The cleaned values, or the sentence that says what is wrong."""
    number = whole_number(days, 1, 730)
    if number is None:
        return "Days are a number from 1 to 730."
    texts = [text.strip() for text in (it, fr, en)]
    if not all(texts):
        return "Write the text in all three languages."
    return (number, *texts)


@router.post("/settings/aftercare")
def add_rule(
    request: Request,
    days_after: str = Form("", max_length=6),
    text_it: str = Form("", max_length=1000),
    text_fr: str = Form("", max_length=1000),
    text_en: str = Form("", max_length=1000),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.dentist_only),
):
    fields = _rule_fields(days_after, text_it, text_fr, text_en)
    if isinstance(fields, str):
        typed = {"new": {"days": days_after, "it": text_it, "fr": text_fr, "en": text_en}}
        return _show(request, db, user, fields, 400, typed)
    with db:
        begin(db)
        db.execute(
            """INSERT INTO aftercare_rules (clinic_id, days_after, text_it, text_fr, text_en)
               VALUES (?, ?, ?, ?, ?)""",
            (user.clinic_id, *fields),
        )
        reminders.recalculate_clinic(db, user.clinic_id)
        audit.record(db, user.clinic_id, user.id, "settings")
    return RedirectResponse("/settings?done=saved#aftercare", status_code=303)


@router.post("/settings/aftercare/{rule_id}")
def change_rule(
    request: Request,
    rule_id: int,
    action: str = Form(max_length=10),
    days_after: str = Form("", max_length=6),
    text_it: str = Form("", max_length=1000),
    text_fr: str = Form("", max_length=1000),
    text_en: str = Form("", max_length=1000),
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.dentist_only),
):
    rule = db.execute(
        "SELECT * FROM aftercare_rules WHERE id = ? AND clinic_id = ?", (rule_id, user.clinic_id)
    ).fetchone()
    if rule is None:
        raise HTTPException(status_code=404, detail="There is no such rule.")
    if action not in ("save", "switch", "delete"):
        return _show(request, db, user, "Choose what to do with the rule.", 400)
    with db:
        begin(db)
        if action == "save":
            fields = _rule_fields(days_after, text_it, text_fr, text_en)
            if isinstance(fields, str):
                typed = {
                    "rule": rule_id,
                    "days": days_after,
                    "it": text_it,
                    "fr": text_fr,
                    "en": text_en,
                }
                return _show(request, db, user, fields, 400, typed)
            db.execute(
                """UPDATE aftercare_rules SET days_after = ?, text_it = ?, text_fr = ?, text_en = ?
                   WHERE id = ?""",
                (*fields, rule_id),
            )
        elif action == "switch":
            db.execute("UPDATE aftercare_rules SET active = 1 - active WHERE id = ?", (rule_id,))
        else:
            if db.execute("SELECT 1 FROM reminders WHERE rule_id = ?", (rule_id,)).fetchone():
                return _show(
                    request, db, user, "This rule was used already. Switch it off instead.", 409
                )
            db.execute("DELETE FROM aftercare_rules WHERE id = ?", (rule_id,))
        reminders.recalculate_clinic(db, user.clinic_id)
        audit.record(db, user.clinic_id, user.id, "settings")
    return RedirectResponse("/settings?done=saved#aftercare", status_code=303)


@router.get("/activity", response_class=HTMLResponse)
def activity(
    request: Request,
    case: str = "",
    number: int = 1,
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.dentist_only),
):
    case_filter = int(case) if case.strip().isdecimal() and len(case.strip()) < 12 else None
    where, args = "a.clinic_id = ?", [user.clinic_id]
    if case_filter is not None:
        where += " AND a.case_id = ?"
        args.append(case_filter)
    total = db.execute(f"SELECT COUNT(*) AS n FROM activity a WHERE {where}", args).fetchone()["n"]  # noqa: S608
    pages = max(1, -(-total // PAGE_SIZE))
    number = min(max(number, 1), pages)
    rows = db.execute(
        f"""SELECT a.id, a.action, a.case_id, a.at, u.name AS who, c.id AS case_exists
            FROM activity a LEFT JOIN users u ON u.id = a.user_id
            LEFT JOIN cases c ON c.id = a.case_id AND c.clinic_id = a.clinic_id
            WHERE {where} ORDER BY a.id DESC LIMIT ? OFFSET ?""",  # noqa: S608
        [*args, PAGE_SIZE, (number - 1) * PAGE_SIZE],
    ).fetchall()
    return page(
        request,
        "desk/activity.html",
        rows=rows,
        words=audit.ACTIONS,
        case_filter=case_filter,
        number=number,
        pages=pages,
        total=total,
    )
