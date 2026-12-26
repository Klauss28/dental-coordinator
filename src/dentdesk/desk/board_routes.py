"""The board: one column per stage, a card per patient, and what waits for whom."""

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from .. import auth, cases
from ..clinic import reminders
from ..db import get_db
from ..web.render import page
from .common import parse_time, patient_label, when_text

router = APIRouter()
CLOSED_SHOWN = 10


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _waiting_labels(case: sqlite3.Row, draft_kinds: set[str], quote_draft: bool) -> list[str]:
    labels = []
    if case["urgent"]:
        labels.append("Urgent")
    if case["needs_desk"]:
        reason = case["desk_reason"]
        labels.append(f"Needs you: {reason}" if reason else "Needs you")
    if draft_kinds & {"chat", "visits", "price"}:
        labels.append("Reply to approve")
    if "quote" in draft_kinds or quote_draft:
        labels.append("Quote to check")
    if "reminder" in draft_kinds:
        labels.append("Reminder to approve")
    return labels


def cards_of(db: sqlite3.Connection, clinic_id: int, query: str = "") -> list[dict]:
    """A card per case of this clinic, sorted: urgent first, then waiting, then most recent."""
    sql = "SELECT * FROM cases WHERE clinic_id = ?"
    args: list = [clinic_id]
    query = query.strip()[:80]
    if query:
        sql += " AND (name LIKE ? ESCAPE '\\' OR phone LIKE ? ESCAPE '\\')"
        digits = "".join(ch for ch in query if ch.isdigit())
        args += [_like(query), _like(digits) if digits else _like(query)]
    rows = db.execute(sql, args).fetchall()

    wishes: dict[int, list[str]] = {}
    for row in db.execute(
        """SELECT w.case_id, w.quantity, p.name_en FROM wishes w
           JOIN prices p ON p.id = w.price_id AND p.clinic_id = w.clinic_id
           WHERE w.clinic_id = ? ORDER BY p.name_en""",
        (clinic_id,),
    ):
        text = f"{row['quantity']} × {row['name_en']}" if row["quantity"] else row["name_en"]
        wishes.setdefault(row["case_id"], []).append(text)
    pictures = {
        row["case_id"]: row["n"]
        for row in db.execute(
            "SELECT case_id, COUNT(*) AS n FROM files WHERE clinic_id = ? GROUP BY case_id",
            (clinic_id,),
        )
    }
    drafts: dict[int, set[str]] = {}
    for row in db.execute(
        "SELECT DISTINCT case_id, kind FROM messages WHERE clinic_id = ? AND status = 'draft'",
        (clinic_id,),
    ):
        drafts.setdefault(row["case_id"], set()).add(row["kind"])
    quote_drafts = {
        row["case_id"]
        for row in db.execute(
            "SELECT DISTINCT case_id FROM quotes WHERE clinic_id = ? AND status = 'draft'",
            (clinic_id,),
        )
    }

    cards = []
    for case in rows:
        last = case["last_in_at"] or case["created_at"]
        labels = _waiting_labels(case, drafts.get(case["id"], set()), case["id"] in quote_drafts)
        cards.append(
            {
                "id": case["id"],
                "name": patient_label(case),
                "stage": case["stage"],
                "language": case["language"],
                "wishes": ", ".join(wishes.get(case["id"], [])),
                "pictures": pictures.get(case["id"], 0),
                "last": when_text(case["last_in_at"]),
                "labels": labels,
                "urgent": bool(case["urgent"]),
                "waiting": bool(labels),
                "_recent": parse_time(last),
            }
        )
    cards.sort(key=lambda card: card["_recent"], reverse=True)
    cards.sort(key=lambda card: (not card["urgent"], not card["waiting"]))
    return cards


@router.get("/", response_class=HTMLResponse)
def board(
    request: Request,
    q: str = "",
    closed: str = "",
    db: sqlite3.Connection = Depends(get_db),
    user: auth.User = Depends(auth.current_user),
):
    reminders.make_due(db, user.clinic_id)
    query = q.strip()[:80]
    everyone = cards_of(db, user.clinic_id, query)
    columns = []
    for key, label in cases.STAGES.items():
        mine = [card for card in everyone if card["stage"] == key]
        shown = mine
        if key == "closed" and closed != "all" and not query:
            shown = mine[:CLOSED_SHOWN]
        columns.append({"key": key, "label": label, "cards": shown, "total": len(mine)})
    waiting = [card for card in everyone if card["waiting"] and card["stage"] != "closed"]
    return page(
        request,
        "desk/board.html",
        columns=columns,
        waiting=waiting,
        query=query,
        found=len(everyone),
    )
