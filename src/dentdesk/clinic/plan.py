"""The trip, the visits and the calendar.

Times are written as ISO text with the offset of Europe/Tirane, so the summer-time change is in
the text itself. A calendar title holds the case number and nothing about the patient.

None of these functions commits; the route wraps the whole action in `with db:`."""

import secrets
import sqlite3
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol

from .. import cases, config, outbox
from ..money import whole_number
from . import langs, reminders

TZ = config.TIMEZONE
PURPOSES = {"first": "First visit", "treatment": "Treatment", "check": "Check-up"}
MINUTES = (30, 45, 60, 90, 120, 180)
_PURPOSE_TEXT = {
    "it": {"first": "prima visita", "treatment": "trattamento", "check": "controllo"},
    "fr": {"first": "première consultation", "treatment": "soins", "check": "contrôle"},
    "en": {"first": "first visit", "treatment": "treatment", "check": "check-up"},
}
_TEXT = {
    "it": {
        "intro": "ecco le date per le visite presso {clinic}:",
        "trip": "Il suo viaggio: arrivo {arrive}, partenza {leave}.",
        "visits": "Le visite:",
        "line": "{day}, ore {time} ({minutes} min): {purpose}",
        "zone": "Gli orari sono in ora di Tirana.",
        "ask": "Ci faccia sapere se queste date vanno bene o se qualcosa deve cambiare.",
    },
    "fr": {
        "intro": "voici les dates de vos rendez-vous chez {clinic} :",
        "trip": "Votre voyage : arrivée {arrive}, départ {leave}.",
        "visits": "Les rendez-vous :",
        "line": "{day}, à {time} ({minutes} min) : {purpose}",
        "zone": "Les heures sont à l'heure de Tirana.",
        "ask": "Dites-nous si ces dates vous conviennent ou si quelque chose doit changer.",
    },
    "en": {
        "intro": "here are the dates of your visits at {clinic}:",
        "trip": "Your trip: arrival {arrive}, departure {leave}.",
        "visits": "The visits:",
        "line": "{day}, {time} ({minutes} min): {purpose}",
        "zone": "All times are Tirana time.",
        "ask": "Please tell us if these dates suit you, or if anything needs to change.",
    },
}


class Refused(Exception):
    """The action may not happen. The text says why, for the person at the desk."""


# ---- the calendar ----------------------------------------------------------------------------


class Calendar(Protocol):
    """What the visits need from a calendar. Google Calendar can stand behind it later."""

    def add(self, clinic_id: int, title: str, starts_at: str, ends_at: str) -> str: ...

    def change(
        self, clinic_id: int, event_id: str, title: str, starts_at: str, ends_at: str
    ) -> None: ...

    def remove(self, clinic_id: int, event_id: str) -> None: ...


class LocalCalendar:
    """The calendar of the first version: a table in the database."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def add(self, clinic_id: int, title: str, starts_at: str, ends_at: str) -> str:
        event_id = secrets.token_hex(8)
        self.db.execute(
            "INSERT INTO calendar_events (id, clinic_id, title, starts_at, ends_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (event_id, clinic_id, title, starts_at, ends_at),
        )
        return event_id

    def change(
        self, clinic_id: int, event_id: str, title: str, starts_at: str, ends_at: str
    ) -> None:
        self.db.execute(
            "UPDATE calendar_events SET title = ?, starts_at = ?, ends_at = ? "
            "WHERE id = ? AND clinic_id = ?",
            (title, starts_at, ends_at, event_id, clinic_id),
        )

    def remove(self, clinic_id: int, event_id: str) -> None:
        self.db.execute(
            "DELETE FROM calendar_events WHERE id = ? AND clinic_id = ?", (event_id, clinic_id)
        )


def calendar_for(db: sqlite3.Connection) -> Calendar:
    return LocalCalendar(db)


def forget_case(db: sqlite3.Connection, case_id: int) -> None:
    """Take the visits of a case out of the calendar, before the case is deleted. No commit."""
    db.execute(
        "DELETE FROM calendar_events WHERE id IN (SELECT event_id FROM visits "
        "WHERE case_id = ? AND event_id IS NOT NULL)",
        (case_id,),
    )


# ---- times -----------------------------------------------------------------------------------


def _local(day: date, at: time) -> datetime:
    """A Tirana wall-clock time with its offset. A time that does not exist (the hour skipped
    when the clocks go forward) is refused."""
    naive = datetime.combine(day, at)
    aware = naive.replace(tzinfo=TZ)
    if aware.astimezone(UTC).astimezone(TZ).replace(tzinfo=None) != naive:
        raise Refused(
            f"{at:%H:%M} does not exist on {day:%d %b %Y}: the clocks go forward that night. "
            "Pick another time."
        )
    return aware


def _end(start: datetime, minutes: int) -> datetime:
    """The end by real elapsed time, shown in Tirana time."""
    return (start.astimezone(UTC) + timedelta(minutes=minutes)).astimezone(TZ)


def _when(row: sqlite3.Row) -> tuple[datetime, datetime]:
    start = datetime.fromisoformat(row["starts_at"]).astimezone(TZ)
    return start, _end(start, row["minutes"])


def _parse_day(text: str, what: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise Refused(f"{what} is not a date.") from None


def _parse_time(text: str) -> time:
    try:
        return datetime.strptime(text.strip(), "%H:%M").time()
    except ValueError:
        raise Refused("The time is not a time like 09:30.") from None


def _short(start: datetime) -> str:
    return f"{start:%a %d %b %Y, %H:%M}"


# ---- the trip --------------------------------------------------------------------------------


def planned(db: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    rows = db.execute(
        "SELECT * FROM visits WHERE case_id = ? AND status = 'planned'", (case_id,)
    ).fetchall()
    return sorted(rows, key=lambda row: _when(row)[0])


def set_trip(db: sqlite3.Connection, case: sqlite3.Row, arrive: str, leave: str) -> bool:
    """Set or clear the trip. True when it changed. A visit outside the new dates stops it."""
    if not arrive.strip() and not leave.strip():
        new = (None, None)
    elif not arrive.strip() or not leave.strip():
        raise Refused("Enter both the arrival and the departure date, or leave both empty.")
    else:
        first, last = _parse_day(arrive, "The arrival"), _parse_day(leave, "The departure")
        if last < first:
            raise Refused("The departure cannot be before the arrival.")
        new = (first.isoformat(), last.isoformat())
        for visit in planned(db, case["id"]):
            day = _when(visit)[0].date()
            if not first <= day <= last:
                raise Refused(
                    f"The visit on {_short(_when(visit)[0])} would be outside the trip. "
                    "Move or cancel that visit first."
                )
    if new == (case["arrive_on"], case["leave_on"]):
        return False
    db.execute(
        "UPDATE cases SET arrive_on = ?, leave_on = ? WHERE id = ? AND clinic_id = ?",
        (*new, case["id"], case["clinic_id"]),
    )
    if new[1]:  # a quote that is still a draft covers the trip; the dentist sees and approves it
        db.execute(
            "UPDATE quotes SET valid_until = ? "
            "WHERE case_id = ? AND status = 'draft' AND valid_until < ?",
            (new[1], case["id"], new[1]),
        )
    _changed(db, case["id"], case["clinic_id"])
    return True


# ---- the visits ------------------------------------------------------------------------------


def get_visit(db: sqlite3.Connection, case: sqlite3.Row, visit_id: int) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM visits WHERE id = ? AND case_id = ? AND clinic_id = ?",
        (visit_id, case["id"], case["clinic_id"]),
    ).fetchone()
    if row is None:
        raise Refused("This visit is gone. Open the case again.")
    return row


def _overlapping(
    db: sqlite3.Connection,
    clinic_id: int,
    start: datetime,
    end: datetime,
    skip: int | None = None,
) -> list[sqlite3.Row]:
    """Planned visits of the clinic that overlap this time."""
    near = db.execute(
        """SELECT * FROM visits WHERE clinic_id = ? AND status = 'planned' AND id != ?
           AND substr(starts_at, 1, 10) BETWEEN ? AND ?""",
        (
            clinic_id,
            skip or 0,
            (start.date() - timedelta(days=1)).isoformat(),
            (start.date() + timedelta(days=1)).isoformat(),
        ),
    ).fetchall()
    found = []
    for row in near:
        other_start, other_end = _when(row)
        if other_start < end and start < other_end:
            found.append(row)
    return found


def _check_visit(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    day_text: str,
    time_text: str,
    minutes_text: str,
    skip: int | None = None,
) -> tuple[datetime, int]:
    day = _parse_day(day_text, "The day")
    at = _parse_time(time_text)
    minutes = whole_number(minutes_text, 10, 600)
    if minutes is None:
        raise Refused("The length is a number of minutes from 10 to 600.")
    start = _local(day, at)
    end = _end(start, minutes)
    if start <= config.now():
        raise Refused("That time is in the past.")
    if case["arrive_on"] and not (
        date.fromisoformat(case["arrive_on"]) <= day <= date.fromisoformat(case["leave_on"])
    ):
        raise Refused(
            f"{day:%d %b %Y} is outside the trip "
            f"({date.fromisoformat(case['arrive_on']):%d %b} to "
            f"{date.fromisoformat(case['leave_on']):%d %b %Y}). Change the trip first."
        )
    if end.date() != start.date() or end.time() > time(23, 59):
        raise Refused("The visit would end after 23:59. Make it shorter or start it earlier.")
    for other in _overlapping(db, case["clinic_id"], start, end, skip):
        if other["case_id"] == case["id"]:
            raise Refused(
                f"This patient already has a visit at {_short(_when(other)[0])} that overlaps it."
            )
    return start, minutes


def add_visit(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    day: str,
    at: str,
    minutes: str,
    purpose: str,
) -> int:
    if purpose not in PURPOSES:
        raise Refused("Choose what the visit is for.")
    start, length = _check_visit(db, case, day, at, minutes)
    visit_id = db.execute(
        """INSERT INTO visits (clinic_id, case_id, starts_at, minutes, purpose)
           VALUES (?, ?, ?, ?, ?)""",
        (case["clinic_id"], case["id"], start.isoformat(timespec="seconds"), length, purpose),
    ).lastrowid
    cases.advance(db, case["id"], "booked")
    _changed(db, case["id"], case["clinic_id"])
    return visit_id


def move_visit(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    visit_id: int,
    day: str,
    at: str,
    minutes: str,
) -> None:
    visit = get_visit(db, case, visit_id)
    if visit["status"] != "planned":
        raise Refused("A cancelled visit cannot be moved. Add a new one.")
    start, length = _check_visit(db, case, day, at, minutes, skip=visit_id)
    db.execute(
        "UPDATE visits SET starts_at = ?, minutes = ? WHERE id = ?",
        (start.isoformat(timespec="seconds"), length, visit_id),
    )
    _changed(db, case["id"], case["clinic_id"])


def cancel_visit(db: sqlite3.Connection, case: sqlite3.Row, visit_id: int) -> None:
    visit = get_visit(db, case, visit_id)
    if visit["status"] != "planned":
        raise Refused("This visit is already cancelled.")
    db.execute("UPDATE visits SET status = 'cancelled' WHERE id = ?", (visit_id,))
    _changed(db, case["id"], case["clinic_id"])


def _changed(db: sqlite3.Connection, case_id: int, clinic_id: int) -> None:
    """After a change to trip or visits: calendar, a waiting dates message, reminders."""
    calendar = calendar_for(db)
    visits = planned(db, case_id)
    for number, visit in enumerate(visits, start=1):
        start, end = _when(visit)
        title = f"Case {case_id}: visit {number} of {len(visits)}"
        times = (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"))
        if visit["event_id"]:
            calendar.change(clinic_id, visit["event_id"], title, *times)
        else:
            event_id = calendar.add(clinic_id, title, *times)
            db.execute("UPDATE visits SET event_id = ? WHERE id = ?", (event_id, visit["id"]))
    for gone in db.execute(
        "SELECT id, event_id FROM visits WHERE case_id = ? AND status = 'cancelled' "
        "AND event_id IS NOT NULL",
        (case_id,),
    ).fetchall():
        calendar.remove(clinic_id, gone["event_id"])
        db.execute("UPDATE visits SET event_id = NULL WHERE id = ?", (gone["id"],))
    # A message with the dates that still waits is out of date now.
    db.execute(
        "UPDATE messages SET status = 'discarded' "
        "WHERE case_id = ? AND kind = 'visits' AND status = 'draft'",
        (case_id,),
    )
    reminders.recalculate(db, case_id)


# ---- the message with the dates --------------------------------------------------------------


def dates_text(db: sqlite3.Connection, case: sqlite3.Row) -> str:
    """The message with the trip and the planned visits, in the patient's language."""
    language = case["language"]
    texts = _TEXT[language]
    clinic = cases.clinic(db, case["clinic_id"])
    parts = [
        f"{langs.greet(case['name'], language)}\n{texts['intro'].format(clinic=clinic['name'])}"
    ]
    if case["arrive_on"]:
        parts.append(
            texts["trip"].format(
                arrive=langs.weekday_date(date.fromisoformat(case["arrive_on"]), language),
                leave=langs.weekday_date(date.fromisoformat(case["leave_on"]), language),
            )
        )
    lines = []
    for visit in planned(db, case["id"]):
        start = _when(visit)[0]
        lines.append(
            "• "
            + texts["line"].format(
                day=langs.weekday_date(start.date(), language),
                time=f"{start:%H:%M}",
                minutes=visit["minutes"],
                purpose=_PURPOSE_TEXT[language][visit["purpose"]],
            )
        )
    parts.append(texts["visits"] + "\n" + "\n".join(lines))
    parts.append(texts["zone"] + " " + texts["ask"])
    return "\n\n".join(parts)


def draft_dates(db: sqlite3.Connection, case: sqlite3.Row) -> int:
    """A draft with the trip and all planned visits. It replaces an older one that still waits."""
    if not planned(db, case["id"]):
        raise Refused("There is no planned visit yet. Add a visit first.")
    db.execute(
        "UPDATE messages SET status = 'discarded' "
        "WHERE case_id = ? AND kind = 'visits' AND status = 'draft'",
        (case["id"],),
    )
    try:
        return outbox.add_draft(db, case, dates_text(db, case), kind="visits")
    except outbox.NotAllowed as error:
        raise Refused(str(error)) from error


# ---- what the case page shows ----------------------------------------------------------------


def panel(db: sqlite3.Connection, case: sqlite3.Row) -> dict:
    """What clinic/_plan.html needs. The case page passes it on as `plan`."""
    visits = []
    for row in planned(db, case["id"]):
        start, end = _when(row)
        clashes = _overlapping(db, case["clinic_id"], start, end, skip=row["id"])
        visits.append(
            {
                "id": row["id"],
                "day": start.date().isoformat(),
                "at": f"{start:%H:%M}",
                "until": f"{end:%H:%M}",
                "minutes": row["minutes"],
                "purpose": row["purpose"],
                "purpose_label": PURPOSES[row["purpose"]],
                "past": start <= config.now(),
                "start": start.isoformat(timespec="seconds"),
                "clashes": sorted({f"Case {other['case_id']}" for other in clashes}),
            }
        )
    cancelled = [
        {
            "start": _when(row)[0].isoformat(timespec="seconds"),
            "purpose_label": PURPOSES[row["purpose"]],
        }
        for row in db.execute(
            "SELECT * FROM visits WHERE case_id = ? AND status = 'cancelled'", (case["id"],)
        ).fetchall()
    ]
    waiting = db.execute(
        "SELECT id FROM messages WHERE case_id = ? AND kind = 'visits' AND status = 'draft'",
        (case["id"],),
    ).fetchone()
    last_sent = db.execute(
        "SELECT text FROM messages WHERE case_id = ? AND kind = 'visits' AND status = 'sent' "
        "ORDER BY id DESC LIMIT 1",
        (case["id"],),
    ).fetchone()
    ends = max([case["leave_on"] or "", *(visit["day"] for visit in visits)])
    quote = db.execute(
        "SELECT valid_until, status FROM quotes WHERE case_id = ? ORDER BY version DESC LIMIT 1",
        (case["id"],),
    ).fetchone()
    until = quote["valid_until"] if quote else None
    stale = False
    if last_sent is not None:
        stale = not visits or last_sent["text"] != dates_text(db, case)
    return {
        "case_id": case["id"],
        "quote_ends": until if until and until < ends else None,
        "quote_is_draft": quote is not None and quote["status"] == "draft",
        "arrive_on": case["arrive_on"] or "",
        "leave_on": case["leave_on"] or "",
        "travel_text": case["travel_text"],
        "visits": visits,
        "cancelled": cancelled,
        "draft_waiting": waiting is not None,
        "stale": stale and waiting is None,
        "today": config.today().isoformat(),
        "purposes": PURPOSES,
        "minutes_options": MINUTES,
    }


# ---- the clinic's agenda ---------------------------------------------------------------------


def agenda(db: sqlite3.Connection, clinic_id: int, past: bool = False) -> list[dict]:
    """Visits of the clinic by day, from today on (or the days before today, newest first)."""
    today = config.today().isoformat()
    operator, order = ("<", "DESC") if past else (">=", "ASC")
    rows = db.execute(
        f"""SELECT e.id, e.title, e.starts_at, e.ends_at, v.id AS visit_id, v.purpose,
               v.case_id, c.name AS patient
           FROM calendar_events e
           LEFT JOIN visits v ON v.event_id = e.id AND v.clinic_id = e.clinic_id
           LEFT JOIN cases c ON c.id = v.case_id AND c.clinic_id = e.clinic_id
           WHERE e.clinic_id = ? AND substr(e.starts_at, 1, 10) {operator} ?
           ORDER BY e.starts_at {order} LIMIT 300""",  # noqa: S608 (operator and order are fixed words)
        (clinic_id, today),
    ).fetchall()
    days: dict[str, list[dict]] = {}
    for row in rows:
        start = datetime.fromisoformat(row["starts_at"])
        end = datetime.fromisoformat(row["ends_at"])
        days.setdefault(row["starts_at"][:10], []).append(
            {
                "title": row["title"],
                "from": f"{start:%H:%M}",
                "to": f"{end:%H:%M}",
                "case_id": row["case_id"],
                "patient": row["patient"] or "",
                "purpose": PURPOSES.get(row["purpose"], ""),
            }
        )
    return [{"day": day, "events": events} for day, events in days.items()]
