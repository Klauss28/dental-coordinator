"""Personal quotes: drafted from what the patient asked for, set and approved by a dentist.

None of these functions commits; the route wraps the whole action in `with db:`."""

import hashlib
import json
import sqlite3
from datetime import date, timedelta

from .. import audit, cases, config, notices, outbox
from ..auth import User
from ..money import format_eur, parse_eur, whole_number
from . import langs

VALID_DAYS = 60
MAX_LINES = 30
MAX_DESCRIPTION = 120
MAX_NOTE = 600
EXTRA_ROWS = 3


class Refused(Exception):
    """The action may not happen. The text says why, for the person at the desk."""


def latest(db: sqlite3.Connection, case_id: int) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM quotes WHERE case_id = ? ORDER BY version DESC LIMIT 1", (case_id,)
    ).fetchone()


def lines_of(db: sqlite3.Connection, quote_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY position, id", (quote_id,)
    ).fetchall()


def get(db: sqlite3.Connection, case: sqlite3.Row, quote_id: int) -> sqlite3.Row:
    """A quote of this case, or a Refused. The case itself came from cases.get."""
    row = db.execute(
        "SELECT * FROM quotes WHERE id = ? AND case_id = ? AND clinic_id = ?",
        (quote_id, case["id"], case["clinic_id"]),
    ).fetchone()
    if row is None:
        raise Refused("This quote is gone. Open the case again.")
    return row


def total(lines: list[sqlite3.Row]) -> int:
    return sum(
        line["quantity"] * line["unit_price_cents"]
        for line in lines
        if line["unit_price_cents"] is not None
    )


def valid_until_text(quote: sqlite3.Row) -> date | None:
    return date.fromisoformat(quote["valid_until"]) if quote["valid_until"] else None


def fingerprint(case: sqlite3.Row, quote: sqlite3.Row, lines: list[sqlite3.Row]) -> str:
    """Stands for everything the dentist sees: the form carries it and approval checks it."""
    content = {
        "quote": quote["id"],
        "version": quote["version"],
        "status": quote["status"],
        "note": quote["note"],
        "valid_until": quote["valid_until"],
        "language": case["language"],
        "name": case["name"],
        "lines": [
            [line["position"], line["description"], line["quantity"], line["unit_price_cents"]]
            for line in lines
        ],
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:24]


def problems(quote: sqlite3.Row, lines: list[sqlite3.Row]) -> list[str]:
    """What stops the quote from going out, in words for the dentist."""
    found = []
    if not lines:
        found.append("The quote has no lines.")
    if any(line["unit_price_cents"] is None for line in lines):
        found.append("A line has no price yet.")
    elif lines and total(lines) == 0:
        found.append("The total is 0.")
    until = valid_until_text(quote)
    if until is None:
        found.append("Set the date until which the quote is valid.")
    elif until < config.today():
        found.append("The valid-until date is in the past.")
    return found


# ---- the message the patient gets ------------------------------------------------------------

_TEXT = {
    "it": {
        "intro": "ecco il preventivo personale di {clinic}, preparato dal dentista:",
        "total": "Totale: {amount}",
        "valid": "Il preventivo è valido fino al {date}.",
        "plan": "Il piano definitivo sarà confermato alla prima visita.",
        "ask": "Se ha domande, o desidera comunicarci le date del suo viaggio, ci scriva pure qui.",
        "open": "prezzo da definire",
    },
    "fr": {
        "intro": "voici votre devis personnel de {clinic}, établi par le dentiste :",
        "total": "Total : {amount}",
        "valid": "Le devis est valable jusqu'au {date}.",
        "plan": "Le plan définitif sera confirmé lors de la première visite.",
        "ask": "Si vous avez des questions, ou si vous souhaitez nous indiquer les dates de "
        "votre voyage, écrivez-nous ici.",
        "open": "prix à définir",
    },
    "en": {
        "intro": "here is your personal quote from {clinic}, prepared by the dentist:",
        "total": "Total: {amount}",
        "valid": "This quote is valid until {date}.",
        "plan": "The final plan is confirmed at the first visit.",
        "ask": "If you have any questions, or want to tell us your travel dates, just reply here.",
        "open": "price to be set",
    },
}


def line_text(line: sqlite3.Row, language: str) -> str:
    texts = _TEXT[language]
    if line["unit_price_cents"] is None:
        amount = texts["open"]
    else:
        amount = format_eur(line["quantity"] * line["unit_price_cents"], language)
    prefix = f"{line['quantity']} × " if line["quantity"] > 1 else ""
    colon = " :" if language == "fr" else ":"
    return f"{prefix}{line['description']}{colon} {amount}"


def message_text(
    db: sqlite3.Connection, case: sqlite3.Row, quote: sqlite3.Row, lines: list[sqlite3.Row]
) -> str:
    language = case["language"]
    texts = _TEXT[language]
    clinic = cases.clinic(db, case["clinic_id"])
    parts = [
        f"{langs.greet(case['name'], language)}\n{texts['intro'].format(clinic=clinic['name'])}",
        "\n".join(f"• {line_text(line, language)}" for line in lines),
        texts["total"].format(amount=format_eur(total(lines), language)),
    ]
    note = quote["note"].strip()
    if note:
        parts.append(note)
    until = valid_until_text(quote)
    closing = []
    if until:
        closing.append(texts["valid"].format(date=langs.long_date(until, language)))
    closing += [texts["plan"], texts["ask"]]
    parts.append(" ".join(closing))
    return "\n\n".join(parts)


# ---- making and changing ---------------------------------------------------------------------


def _new_quote(db: sqlite3.Connection, case: sqlite3.Row, version: int, note: str = "") -> int:
    until = (config.today() + timedelta(days=VALID_DAYS)).isoformat()
    until = max(until, case["leave_on"] or "")  # a known trip is covered
    return db.execute(
        """INSERT INTO quotes (clinic_id, case_id, version, note, valid_until, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (case["clinic_id"], case["id"], version, note, until, config.stamp()),
    ).lastrowid


def draft_from_wishes(db: sqlite3.Connection, case: sqlite3.Row) -> int | None:
    """A first quote with the clinic's own prices, if the case has none yet. Returns its ID, or
    None when there is already one. Sets the stage to "quote". No commit.

    The price comes from the price folder, never from an amount the patient wrote. The entry
    does not have to be approved: the dentist checks every line anyway."""
    if latest(db, case["id"]) is not None:
        return None
    quote_id = _new_quote(db, case, 1)
    wishes = db.execute(
        """SELECT w.quantity, p.name_it, p.name_fr, p.name_en, p.price_cents FROM wishes w
           JOIN prices p ON p.id = w.price_id AND p.clinic_id = w.clinic_id
           WHERE w.case_id = ? AND w.clinic_id = ? AND p.archived = 0 ORDER BY w.rowid""",
        (case["id"], case["clinic_id"]),
    ).fetchall()
    language = case["language"]
    for position, wish in enumerate(wishes, start=1):
        db.execute(
            """INSERT INTO quote_lines (quote_id, position, description, quantity, unit_price_cents)
               VALUES (?, ?, ?, ?, ?)""",
            (
                quote_id,
                position,
                wish[f"name_{language}"],
                wish["quantity"] or 1,
                wish["price_cents"],
            ),
        )
    cases.advance(db, case["id"], "quote")
    return quote_id


def _replace_lines(
    db: sqlite3.Connection, quote_id: int, rows: list[tuple[str, int, int | None]]
) -> None:
    db.execute("DELETE FROM quote_lines WHERE quote_id = ?", (quote_id,))
    db.executemany(
        """INSERT INTO quote_lines (quote_id, position, description, quantity, unit_price_cents)
           VALUES (?, ?, ?, ?, ?)""",
        [(quote_id, position, *row) for position, row in enumerate(rows, start=1)],
    )


def save(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    quote_id: int,
    *,
    note: str,
    valid_until: str,
    rows: list[tuple[str, str, str]],
    remove: set[int],
    folder_price: int | None = None,
    folder_quantity: str = "",
) -> None:
    """Save the draft as the person sees it. Rows are (description, quantity, price) as typed;
    a row with nothing in it is an empty extra row. Nothing is saved if anything is wrong."""
    quote = get(db, case, quote_id)
    if quote["status"] != "draft":
        raise Refused("This quote was already approved. Make a new version to change it.")
    errors = []
    kept: list[tuple[str, int, int | None]] = []
    for index, (description, quantity, price) in enumerate(rows):
        if index in remove or not (description.strip() or quantity.strip() or price.strip()):
            continue
        number = f"Line {index + 1}: "
        description = " ".join(description.split())
        if not description:
            errors.append(number + "write what the line is for.")
            continue
        if len(description) > MAX_DESCRIPTION:
            errors.append(number + f"the text is longer than {MAX_DESCRIPTION} characters.")
        count = whole_number(quantity, 1, 99) if quantity.strip() else 1
        if count is None:
            errors.append(number + "the quantity is a whole number from 1 to 99.")
            continue
        cents = None
        if price.strip():
            cents = parse_eur(price)
            if cents is None:
                errors.append(number + "the price is not an amount in euro, for example 450.")
                continue
        kept.append((description, count, cents))
    if folder_price:
        entry = db.execute(
            "SELECT * FROM prices WHERE id = ? AND clinic_id = ? AND archived = 0",
            (folder_price, case["clinic_id"]),
        ).fetchone()
        if entry is None:
            errors.append("That price entry is not in the folder any more.")
        else:
            wanted = whole_number(folder_quantity.strip() or "1", 1, 99)
            if wanted is None:
                errors.append("The quantity of the added line is a whole number from 1 to 99.")
            else:
                kept.append((entry[f"name_{case['language']}"], wanted, entry["price_cents"]))
    if len(kept) > MAX_LINES:
        errors.append(f"A quote has at most {MAX_LINES} lines.")
    note = note.replace("\r\n", "\n").strip()
    if len(note) > MAX_NOTE:
        errors.append(f"The note is longer than {MAX_NOTE} characters.")
    until = None
    if valid_until.strip():
        try:
            until = date.fromisoformat(valid_until.strip()).isoformat()
        except ValueError:
            errors.append("The valid-until date is not a date.")
    if errors:
        raise Refused("The quote was not saved. " + " ".join(errors))
    _replace_lines(db, quote_id, kept)
    db.execute("UPDATE quotes SET note = ?, valid_until = ? WHERE id = ?", (note, until, quote_id))


def new_version(db: sqlite3.Connection, case: sqlite3.Row) -> int:
    """Copy the newest quote into a new draft. The old one is replaced when the new one is
    approved, not before."""
    quote = latest(db, case["id"])
    if quote is None:
        raise Refused("There is no quote to copy.")
    if quote["status"] == "draft":
        raise Refused("There is already a draft. Change that one.")
    new_id = _new_quote(db, case, quote["version"] + 1, quote["note"])
    db.execute(
        """INSERT INTO quote_lines (quote_id, position, description, quantity, unit_price_cents)
           SELECT ?, position, description, quantity, unit_price_cents FROM quote_lines
           WHERE quote_id = ?""",
        (new_id, quote["id"]),
    )
    return new_id


def approve(
    db: sqlite3.Connection, user: User, case: sqlite3.Row, quote_id: int, seen: str
) -> None:
    """A dentist approves exactly the quote they saw, and it goes to the patient. Everything
    happens in the caller's transaction, so if a step fails nothing stays."""
    if not user.is_dentist:
        raise Refused("Only a dentist can approve a quote.")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    case = cases.get(db, user.clinic_id, case["id"])
    quote = get(db, case, quote_id)
    lines = lines_of(db, quote_id)
    if quote["status"] != "draft":
        raise Refused("This quote was already approved.")
    if seen != fingerprint(case, quote, lines):
        raise Refused(
            "The quote changed while you were looking at it, or the patient's name or language "
            "did. It was not sent. Read it again and approve it again."
        )
    if found := problems(quote, lines):
        raise Refused("The quote was not sent. " + " ".join(found))
    db.execute(
        "UPDATE quotes SET status = 'approved', approved_by = ?, approved_at = ? WHERE id = ?",
        (user.id, config.stamp(), quote_id),
    )
    db.execute(
        "UPDATE quotes SET status = 'replaced' "
        "WHERE case_id = ? AND id != ? AND status = 'approved'",
        (case["id"], quote_id),
    )
    text = message_text(db, case, quote, lines)
    if len(text) > outbox.MAX_CHARS:
        raise Refused("The message is too long. Remove a line or shorten the note.")
    try:
        message_id = outbox.add_draft(
            db, case, text, kind="quote", author="person", quote_id=quote_id
        )
        outbox.approve_and_send(db, user, case["id"], message_id)
        # "We are preparing your quote" is over. Any other waiting reply stays.
        outbox.drop_replies_saying(db, case["id"], notices.QUOTE_COMING[case["language"]])
    except outbox.NotAllowed as error:
        raise Refused(str(error)) from error
    cases.advance(db, case["id"], "sent")
    audit.record(db, user.clinic_id, user.id, "approve_quote", case["id"])


# ---- what the case page shows ----------------------------------------------------------------


def _line_view(line: sqlite3.Row) -> dict:
    cents = line["unit_price_cents"]
    return {
        "description": line["description"],
        "quantity": line["quantity"],
        "price": amount(cents),
        "price_cents": cents,
        "sum_cents": None if cents is None else cents * line["quantity"],
    }


def amount(cents: int | None) -> str:
    if cents is None:
        return ""
    whole, rest = divmod(cents, 100)
    return f"{whole}.{rest:02d}" if rest else str(whole)


def _no_number(db: sqlite3.Connection, case: sqlite3.Row, lines: list[sqlite3.Row]) -> list[str]:
    """Names of wishes where the patient gave no number and the line still has the default 1."""
    language = case["language"]
    names = []
    rows = db.execute(
        """SELECT p.name_it, p.name_fr, p.name_en FROM wishes w JOIN prices p ON p.id = w.price_id
           WHERE w.case_id = ? AND w.clinic_id = ? AND w.quantity IS NULL""",
        (case["id"], case["clinic_id"]),
    ).fetchall()
    for row in rows:
        name = row[f"name_{language}"]
        if any(line["description"] == name and line["quantity"] == 1 for line in lines):
            names.append(name)
    return names


def _sent_text(db: sqlite3.Connection, quote: sqlite3.Row) -> str | None:
    """What the patient really got. The name or the language may have changed since then."""
    row = db.execute(
        "SELECT text FROM messages WHERE quote_id = ? AND status = 'sent' ORDER BY id DESC LIMIT 1",
        (quote["id"],),
    ).fetchone()
    return row["text"] if row else None


def panel(db: sqlite3.Connection, case: sqlite3.Row) -> dict:
    """What clinic/_quote.html needs. The case page passes it on as `quote`."""
    current = latest(db, case["id"])
    folder = db.execute(
        "SELECT id, name_en, price_cents FROM prices WHERE clinic_id = ? AND archived = 0 "
        "ORDER BY name_en COLLATE NOCASE",
        (case["clinic_id"],),
    ).fetchall()
    data: dict = {"current": None, "folder": folder, "case_id": case["id"]}
    if current is None:
        data["wishes"] = db.execute(
            "SELECT COUNT(*) AS n FROM wishes WHERE case_id = ? AND clinic_id = ?",
            (case["id"], case["clinic_id"]),
        ).fetchone()["n"]
        return data
    lines = lines_of(db, current["id"])
    is_draft = current["status"] == "draft"
    data.update(
        current=current,
        is_draft=is_draft,
        lines=[_line_view(line) for line in lines],
        total_cents=total(lines),
        has_open_price=any(line["unit_price_cents"] is None for line in lines),
        fingerprint=fingerprint(case, current, lines),
        preview=_sent_text(db, current) or message_text(db, case, current, lines),
        problems=problems(current, lines) if is_draft else [],
        no_number=_no_number(db, case, lines) if is_draft else [],
        extra_rows=list(range(EXTRA_ROWS)),
        valid_until=current["valid_until"] or "",
        language=case["language"],
        approver=None,
    )
    if current["approved_by"]:
        data["approver"] = db.execute(
            "SELECT name FROM users WHERE id = ?", (current["approved_by"],)
        ).fetchone()
    older = []
    for quote in db.execute(
        "SELECT * FROM quotes WHERE case_id = ? AND id != ? ORDER BY version DESC",
        (case["id"], current["id"]),
    ):
        old_lines = lines_of(db, quote["id"])
        older.append(
            {
                "quote": quote,
                "lines": [_line_view(line) for line in old_lines],
                "total_cents": total(old_lines),
            }
        )
    data["older"] = older
    return data
