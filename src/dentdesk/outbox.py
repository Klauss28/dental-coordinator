"""The only way a message gets to a patient.

- `add_draft` stores a draft. It reaches nobody.
- `approve_and_send` is a person saying yes to one text.
- `send_price_answer` sends prices the clinic approved in its price folder. It takes entry IDs and
  writes the text itself, so no caller can slip in other words or another amount.

The triggers in db.py refuse everything else. None of these functions commits; the caller wraps
the action in `with db:`. "Sent" means a row in `deliveries`: nothing here calls WhatsApp."""

import sqlite3
from dataclasses import dataclass

from . import audit, cases, config, notices
from .auth import User
from .money import format_eur

MAX_CHARS = 4000


class NotAllowed(Exception):
    """The message may not go out. The text says why, for the desk."""


@dataclass(frozen=True)
class PriceItem:
    price_id: int
    quantity: int | None = None  # None: the patient gave no number


def _checked(text: str) -> str:
    """The text as it will go out. Never cut: what a person approves is what the patient gets."""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise NotAllowed("The message is empty.")
    if len(text) > MAX_CHARS:
        raise NotAllowed(
            f"The message has {len(text)} characters. WhatsApp takes at most {MAX_CHARS}. "
            "Nothing was sent. Shorten it."
        )
    return text


def add_draft(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    text: str,
    *,
    kind: str = "chat",
    author: str = "bot",
    note: str = "",
    quote_id: int | None = None,
    reminder_id: int | None = None,
) -> int:
    text = _checked(text)
    cursor = db.execute(
        """INSERT INTO messages (clinic_id, case_id, direction, kind, author, text, status, note,
           quote_id, reminder_id, created_at) VALUES (?, ?, 'out', ?, ?, ?, 'draft', ?, ?, ?, ?)""",
        (
            case["clinic_id"],
            case["id"],
            kind,
            author,
            text,
            note,
            quote_id,
            reminder_id,
            config.stamp(),
        ),
    )
    return cursor.lastrowid


def drop_old_replies(db: sqlite3.Connection, case_id: int) -> None:
    """A new message from the patient makes the bot's waiting reply out of date."""
    db.execute(
        """UPDATE messages SET status = 'discarded'
           WHERE case_id = ? AND status = 'draft' AND kind = 'chat' AND author = 'bot'""",
        (case_id,),
    )


def drop_replies_saying(db: sqlite3.Connection, case_id: int, sentence: str) -> None:
    """Discards the bot's waiting replies that contain exactly this sentence."""
    db.execute(
        """UPDATE messages SET status = 'discarded' WHERE case_id = ? AND status = 'draft'
           AND kind = 'chat' AND author = 'bot' AND instr(text, ?) > 0""",
        (case_id, sentence),
    )


def _draft(db: sqlite3.Connection, case_id: int, message_id: int) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM messages WHERE id = ? AND case_id = ? AND status = 'draft'",
        (message_id, case_id),
    ).fetchone()
    if row is None:
        raise NotAllowed("This draft is gone: it was sent, discarded or replaced.")
    return row


def edit_draft(db: sqlite3.Connection, case_id: int, message_id: int, text: str) -> None:
    row = _draft(db, case_id, message_id)
    text = _checked(text)
    if row["kind"] == "quote" and text != row["text"]:
        raise NotAllowed("A quote is changed in the quote itself, not in its message.")
    if text != row["text"]:
        db.execute(
            "UPDATE messages SET text = ?, author = 'person' WHERE id = ?", (text, message_id)
        )


def approve_and_send(
    db: sqlite3.Connection, user: User, case_id: int, message_id: int, text: str | None = None
) -> None:
    """A person approves this draft, with the text as they see it, and it goes out."""
    case = cases.get(db, user.clinic_id, case_id)
    if text is not None:
        edit_draft(db, case_id, message_id, text)
    row = _draft(db, case_id, message_id)
    if row["kind"] == "quote" and not user.is_dentist:
        raise NotAllowed("Only a dentist can approve a quote.")
    try:
        db.execute(
            "UPDATE messages SET status = 'sent', approved_by = ?, sent_at = ? WHERE id = ?",
            (user.id, config.stamp(), message_id),
        )
    except sqlite3.IntegrityError as error:
        raise NotAllowed(f"Not sent: {error}.") from error
    _deliver(db, case, message_id)
    if row["reminder_id"]:
        db.execute("UPDATE reminders SET status = 'sent' WHERE id = ?", (row["reminder_id"],))
    audit.record(db, user.clinic_id, user.id, "send", case_id)


def discard(db: sqlite3.Connection, user: User, case_id: int, message_id: int) -> str:
    """Throw a draft away. Returns its text."""
    cases.get(db, user.clinic_id, case_id)
    row = _draft(db, case_id, message_id)
    db.execute("UPDATE messages SET status = 'discarded' WHERE id = ?", (message_id,))
    if row["reminder_id"]:
        db.execute("UPDATE reminders SET status = 'cancelled' WHERE id = ?", (row["reminder_id"],))
    audit.record(db, user.clinic_id, user.id, "discard", case_id)
    return row["text"]


def send_price_answer(db: sqlite3.Connection, case: sqlite3.Row, items: list[PriceItem]) -> int:
    """Send list prices without a person looking, or raise NotAllowed and send nothing."""
    clinic = cases.clinic(db, case["clinic_id"])
    if not clinic["auto_prices"]:
        raise NotAllowed("Automatic price answers are switched off.")
    if not items:
        raise NotAllowed("No price entry matches.")
    language = case["language"]
    entries = []
    for item in items:
        entry = db.execute(
            """SELECT * FROM prices WHERE id = ? AND clinic_id = ? AND archived = 0
               AND approved_by IS NOT NULL""",
            (item.price_id, case["clinic_id"]),
        ).fetchone()
        if entry is None:
            raise NotAllowed("A price entry is not approved.")
        entries.append((entry, item.quantity))
    lines = [_price_line(entry, quantity, language) for entry, quantity in entries]
    text = notices.price_answer(language, clinic["name"], lines, notices.privacy_url(clinic, case))
    message_id = add_draft(db, case, text, kind="price")
    db.executemany(
        """INSERT INTO message_prices (message_id, price_id, revision, quantity)
           VALUES (?, ?, ?, ?)""",
        [(message_id, entry["id"], entry["revision"], quantity) for entry, quantity in entries],
    )
    try:
        db.execute(
            "UPDATE messages SET status = 'sent', sent_at = ? WHERE id = ?",
            (config.stamp(), message_id),
        )
    except sqlite3.IntegrityError as error:
        raise NotAllowed(f"Not sent: {error}.") from error
    _deliver(db, case, message_id)
    audit.record(db, case["clinic_id"], None, "auto_price", case["id"])
    return message_id


def _price_line(entry: sqlite3.Row, quantity: int | None, language: str) -> str:
    name = entry[f"name_{language}"]
    unit = notices.UNITS[language][entry["unit"]]
    colon = " :" if language == "fr" else ":"
    line = f"{name}{colon} {format_eur(entry['price_cents'], language)} {unit}"
    if quantity and quantity > 1:
        total = format_eur(entry["price_cents"] * quantity, language)
        line += f" ({quantity} × {format_eur(entry['price_cents'], language)} = {total})"
    return line


def _deliver(db: sqlite3.Connection, case: sqlite3.Row, message_id: int) -> None:
    db.execute(
        """INSERT INTO deliveries (message_id, case_id, phone, text, sent_at)
           SELECT id, case_id, ?, text, sent_at FROM messages WHERE id = ?""",
        (case["phone"], message_id),
    )
