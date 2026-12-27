"""Aftercare reminders. A due one becomes a draft; a person decides whether it goes out.

After the day of the last planned visit, each active rule of the clinic gives one reminder
`days_after` days later. Nothing here sends anything."""

import sqlite3
from datetime import UTC, date, datetime, timedelta

from .. import cases, config, outbox
from . import langs

STATES = {
    "waiting": "Waiting for its day",
    "drafted": "A draft waits for approval",
    "sent": "Sent",
    "cancelled": "Skipped",
}
PREVIEW_CHARS = 160


def _last_visit_day(db: sqlite3.Connection, case_id: int) -> date | None:
    days = [
        datetime.fromisoformat(row["starts_at"]).astimezone(config.TIMEZONE).date()
        for row in db.execute(
            "SELECT starts_at FROM visits WHERE case_id = ? AND status = 'planned'", (case_id,)
        )
    ]
    return max(days) if days else None


def _discard_draft(db: sqlite3.Connection, reminder_id: int) -> None:
    db.execute(
        "UPDATE messages SET status = 'discarded' WHERE reminder_id = ? AND status = 'draft'",
        (reminder_id,),
    )


def _cancel(db: sqlite3.Connection, row: sqlite3.Row) -> None:
    _discard_draft(db, row["id"])
    db.execute("UPDATE reminders SET status = 'cancelled' WHERE id = ?", (row["id"],))


def recalculate(db: sqlite3.Connection, case_id: int) -> None:
    """Make the reminders of a case match its planned visits and the clinic's rules. Call it
    after every change to the visits. Waiting ones move or are cancelled; a drafted one whose
    day moved loses its draft and waits again; sent ones stay. No commit."""
    case = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    last = _last_visit_day(db, case_id)
    rules = db.execute(
        "SELECT * FROM aftercare_rules WHERE clinic_id = ? ORDER BY days_after, id",
        (case["clinic_id"],),
    ).fetchall()
    for rule in rules:
        mine = db.execute(
            "SELECT * FROM reminders WHERE case_id = ? AND rule_id = ? ORDER BY id",
            (case_id, rule["id"]),
        ).fetchall()
        live = [row for row in mine if row["status"] in ("waiting", "drafted")]
        already_sent = any(row["status"] == "sent" for row in mine)
        if last is None or not rule["active"] or already_sent:
            for row in live:
                _cancel(db, row)
            continue
        due = (last + timedelta(days=rule["days_after"])).isoformat()
        if any(row["due_on"] == due and row["status"] == "cancelled" for row in mine):
            # The desk skipped this one on purpose. It stays skipped.
            for row in live:
                _cancel(db, row)
            continue
        keep = next((row for row in live if row["due_on"] == due), None)
        if keep is None and live:
            keep = live[0]
            _discard_draft(db, keep["id"])
            db.execute(
                "UPDATE reminders SET due_on = ?, status = 'waiting' WHERE id = ?",
                (due, keep["id"]),
            )
        elif keep is None:
            if due < config.today().isoformat():
                continue  # a new rule doesn't reach back to old treatments
            db.execute(
                "INSERT INTO reminders (clinic_id, case_id, rule_id, due_on) VALUES (?, ?, ?, ?)",
                (case["clinic_id"], case_id, rule["id"], due),
            )
        for row in live:
            if keep is None or row["id"] != keep["id"]:
                _cancel(db, row)


def recalculate_clinic(db: sqlite3.Connection, clinic_id: int) -> None:
    """After a rule was added, changed or switched: the same for every open case. No commit."""
    for row in db.execute(
        """SELECT DISTINCT c.id FROM cases c JOIN visits v ON v.case_id = c.id
           WHERE c.clinic_id = ? AND c.stage != 'closed'""",
        (clinic_id,),
    ).fetchall():
        recalculate(db, row["id"])


def draft_text(case: sqlite3.Row, rule: sqlite3.Row) -> str:
    return langs.greet_in_text(rule[f"text_{case['language']}"], case["name"], case["language"])


def make_due(db: sqlite3.Connection, clinic_id: int) -> int:
    """Turn reminders that are due into drafts. Safe to call often, also from two requests at
    once. Commits by itself. Returns how many drafts were made.

    One draft per case: when several are overdue, only the latest is drafted and the older ones
    are cancelled. A closed case gets none. A case whose last planned visit is over moves to
    aftercare, also when no reminder is due."""
    today = config.today().isoformat()
    made = 0
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        _start_aftercare(db, clinic_id)
        due = db.execute(
            """SELECT r.id, r.case_id, r.rule_id, r.due_on FROM reminders r
               JOIN cases c ON c.id = r.case_id
               WHERE r.clinic_id = ? AND r.status = 'waiting' AND r.due_on <= ?
               AND c.stage != 'closed' ORDER BY r.case_id, r.due_on, r.id""",
            (clinic_id, today),
        ).fetchall()
        by_case: dict[int, list[sqlite3.Row]] = {}
        for row in due:
            by_case.setdefault(row["case_id"], []).append(row)
        for case_id, rows in by_case.items():
            for old in rows[:-1]:
                db.execute("UPDATE reminders SET status = 'cancelled' WHERE id = ?", (old["id"],))
            newest = rows[-1]
            case = cases.get(db, clinic_id, case_id)
            rule = db.execute(
                "SELECT * FROM aftercare_rules WHERE id = ? AND clinic_id = ?",
                (newest["rule_id"], clinic_id),
            ).fetchone()
            outbox.add_draft(
                db,
                case,
                draft_text(case, rule),
                kind="reminder",
                reminder_id=newest["id"],
            )
            db.execute("UPDATE reminders SET status = 'drafted' WHERE id = ?", (newest["id"],))
            cases.advance(db, case_id, "aftercare")
            made += 1
    return made


def _start_aftercare(db: sqlite3.Connection, clinic_id: int) -> None:
    """Cases whose last planned visit has started move to aftercare."""
    now = config.now()
    latest: dict[int, datetime] = {}
    for row in db.execute(
        """SELECT v.case_id, v.starts_at FROM visits v JOIN cases c ON c.id = v.case_id
           WHERE v.clinic_id = ? AND v.status = 'planned' AND c.stage != 'closed'""",
        (clinic_id,),
    ):
        start = datetime.fromisoformat(row["starts_at"]).astimezone(UTC)
        if row["case_id"] not in latest or start > latest[row["case_id"]]:
            latest[row["case_id"]] = start
    for case_id, start in latest.items():
        if start < now:
            cases.advance(db, case_id, "aftercare")


def skip(db: sqlite3.Connection, case: sqlite3.Row, reminder_id: int) -> bool:
    """The desk does not want this reminder. False when it is not waiting any more. No commit."""
    row = db.execute(
        "SELECT * FROM reminders WHERE id = ? AND case_id = ? AND clinic_id = ?",
        (reminder_id, case["id"], case["clinic_id"]),
    ).fetchone()
    if row is None or row["status"] != "waiting":
        return False
    db.execute("UPDATE reminders SET status = 'cancelled' WHERE id = ?", (reminder_id,))
    return True


def panel(db: sqlite3.Connection, case: sqlite3.Row) -> dict:
    """What clinic/_reminders.html needs. The case page passes it on as `aftercare`."""
    rows = []
    for row in db.execute(
        """SELECT r.id, r.due_on, r.status, a.text_it, a.text_fr, a.text_en, a.days_after
           FROM reminders r JOIN aftercare_rules a ON a.id = r.rule_id AND a.clinic_id = r.clinic_id
           WHERE r.case_id = ? AND r.clinic_id = ? ORDER BY r.due_on, r.id""",
        (case["id"], case["clinic_id"]),
    ):
        text = row[f"text_{case['language']}"]
        if row["status"] in ("drafted", "sent"):
            sent = db.execute(
                "SELECT text FROM messages WHERE reminder_id = ? AND status IN ('draft', 'sent') "
                "ORDER BY id DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            text = sent["text"] if sent else text
        rows.append(
            {
                "id": row["id"],
                "due_on": row["due_on"],
                "status": row["status"],
                "state": STATES[row["status"]],
                "days_after": row["days_after"],
                "preview": text if len(text) <= PREVIEW_CHARS else text[:PREVIEW_CHARS] + "…",
            }
        )
    visits = db.execute(
        "SELECT COUNT(*) AS n FROM visits WHERE case_id = ? AND status = 'planned'", (case["id"],)
    ).fetchone()["n"]
    return {"case_id": case["id"], "reminders": rows, "has_visits": visits > 0}
