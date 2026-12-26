"""The price folder: entries with fixed prices and the words patients use for them.

An entry answers patients only after a dentist approved it, and any change takes the approval
away (a trigger in db.py does that). None of these functions commits; the route wraps the whole
action in `with db:`."""

import csv
import io
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field

from fastapi import HTTPException

from .. import audit, config
from ..auth import User
from ..money import format_eur, parse_eur

UNITS = ("tooth", "arch", "visit", "item")
LANGS = ("it", "fr", "en")
COLUMNS = (
    "code",
    "unit",
    "price_eur",
    "name_it",
    "name_fr",
    "name_en",
    "words_it",
    "words_fr",
    "words_en",
)
MAX_BYTES = 200 * 1024
MAX_ROWS = 500
MAX_WORDS = 30
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")


class Refused(Exception):
    """The action may not happen. The text says why, for the person at the desk."""


@dataclass
class Entry:
    """What a person typed or a file held, checked."""

    code: str
    unit: str
    price_cents: int
    names: dict[str, str]
    words: dict[str, str]


@dataclass
class Checked:
    entry: Entry | None
    problems: list[str] = field(default_factory=list)


def get(db: sqlite3.Connection, clinic_id: int, price_id: int) -> sqlite3.Row:
    """The entry, or a 404 that is the same for a missing one and for another clinic's."""
    row = db.execute(
        "SELECT * FROM prices WHERE id = ? AND clinic_id = ?", (price_id, clinic_id)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="There is no such price entry.")
    return row


def entries(db: sqlite3.Connection, clinic_id: int, archived: bool = False) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM prices WHERE clinic_id = ? AND archived = ? ORDER BY name_en COLLATE NOCASE",
        (clinic_id, int(archived)),
    ).fetchall()


def normalise(text: str) -> str:
    """Lower case, no accents, single spaces: the way words are compared."""
    plain = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return " ".join(plain.split())


def clean_words(text: str) -> str:
    """Words as they are stored: one list, separated by comma and a space, no repeats."""
    seen: set[str] = set()
    kept = []
    for part in re.split(r"[,\n;]", text):
        word = " ".join(part.split())
        if word and normalise(word) not in seen:
            seen.add(normalise(word))
            kept.append(word)
    return ", ".join(kept)


def word_list(text: str) -> list[str]:
    return [word for word in clean_words(text).split(", ") if word]


def amount_text(cents: int) -> str:
    """450 or 450.50: what is typed into a field and written into a file."""
    whole, rest = divmod(cents, 100)
    return f"{whole}.{rest:02d}" if rest else str(whole)


def check(
    code: str,
    unit: str,
    price: str,
    names: dict[str, str],
    words: dict[str, str],
    where: str = "",
) -> Checked:
    """Check one entry. `where` ("Row 7: ") goes in front of every problem."""
    problems = []

    def bad(text: str) -> None:
        problems.append(where + text)

    code = code.strip()
    if not _CODE.fullmatch(code):
        bad("The code is 1 to 40 letters, digits, dots, dashes or underscores, like 'implant'.")
    if unit.strip() not in UNITS:
        bad(f"The unit must be one of: {', '.join(UNITS)}.")
    cents = parse_eur(price)
    if cents is None or cents <= 0:
        bad("The price must be an amount in euro above 0, for example 450 or 450.50.")
    clean_names = {}
    for lang in LANGS:
        name = " ".join(names.get(lang, "").split())
        if not name:
            bad(f"The name in {language_name(lang)} is missing.")
        elif len(name) > 80:
            bad(f"The name in {language_name(lang)} is longer than 80 characters.")
        clean_names[lang] = name
    clean = {}
    for lang in LANGS:
        text = clean_words(words.get(lang, ""))
        listed = word_list(text)
        if len(listed) > MAX_WORDS:
            bad(f"There are more than {MAX_WORDS} words in {language_name(lang)}.")
        if any(len(word) > 60 for word in listed):
            bad(f"A word in {language_name(lang)} is longer than 60 characters.")
        clean[lang] = text
    if not any(clean.values()):
        bad("Give at least one word patients use for it, in at least one language.")
    if problems:
        return Checked(None, problems)
    return Checked(Entry(code, unit.strip(), cents, clean_names, clean))


def language_name(lang: str) -> str:
    return {"it": "Italian", "fr": "French", "en": "English"}[lang]


def create(db: sqlite3.Connection, user: User, entry: Entry) -> int:
    if db.execute(
        "SELECT 1 FROM prices WHERE clinic_id = ? AND code = ? COLLATE NOCASE",
        (user.clinic_id, entry.code),
    ).fetchone():
        raise Refused(f"There is already an entry with the code '{entry.code}'.")
    cursor = db.execute(
        """INSERT INTO prices (clinic_id, code, unit, price_cents, name_it, name_fr, name_en,
           words_it, words_fr, words_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            user.clinic_id,
            entry.code,
            entry.unit,
            entry.price_cents,
            entry.names["it"],
            entry.names["fr"],
            entry.names["en"],
            entry.words["it"],
            entry.words["fr"],
            entry.words["en"],
        ),
    )
    audit.record(db, user.clinic_id, user.id, "change_price")
    return cursor.lastrowid


def _differs(row: sqlite3.Row, entry: Entry) -> bool:
    return (
        row["code"] != entry.code
        or row["unit"] != entry.unit
        or row["price_cents"] != entry.price_cents
        or any(row[f"name_{lang}"] != entry.names[lang] for lang in LANGS)
        or any(clean_words(row[f"words_{lang}"]) != entry.words[lang] for lang in LANGS)
    )


def update(db: sqlite3.Connection, user: User, price_id: int, entry: Entry) -> bool:
    """Change an entry. True when something changed (and so the approval is gone)."""
    row = get(db, user.clinic_id, price_id)
    if not _differs(row, entry):
        return False
    clash = db.execute(
        "SELECT 1 FROM prices WHERE clinic_id = ? AND code = ? COLLATE NOCASE AND id != ?",
        (user.clinic_id, entry.code, price_id),
    ).fetchone()
    if clash:
        raise Refused(f"There is already an entry with the code '{entry.code}'.")
    db.execute(
        """UPDATE prices SET code = ?, unit = ?, price_cents = ?, name_it = ?, name_fr = ?,
           name_en = ?, words_it = ?, words_fr = ?, words_en = ? WHERE id = ? AND clinic_id = ?""",
        (
            entry.code,
            entry.unit,
            entry.price_cents,
            entry.names["it"],
            entry.names["fr"],
            entry.names["en"],
            entry.words["it"],
            entry.words["fr"],
            entry.words["en"],
            price_id,
            user.clinic_id,
        ),
    )
    audit.record(db, user.clinic_id, user.id, "change_price")
    return True


def approve(db: sqlite3.Connection, user: User, price_id: int, revision: int) -> None:
    """Approve exactly the revision the dentist saw."""
    approve_many(db, user, [(price_id, revision)])


def approve_many(db: sqlite3.Connection, user: User, seen: list[tuple[int, int]]) -> None:
    """All or nothing: if one entry changed, was archived or is gone, nothing is approved."""
    if not user.is_dentist:
        raise Refused("Only a dentist can approve price entries.")
    if not seen:
        raise Refused("There is nothing to approve.")
    for price_id, revision in seen:
        row = db.execute(
            "SELECT revision, archived FROM prices WHERE id = ? AND clinic_id = ?",
            (price_id, user.clinic_id),
        ).fetchone()
        if row is None or row["archived"] or row["revision"] != revision:
            raise Refused(
                "An entry was changed or archived while you were looking at it. "
                "Nothing was approved. Look at the list again."
            )
    for price_id, revision in seen:
        db.execute(
            """UPDATE prices SET approved_by = ?, approved_at = ?
               WHERE id = ? AND clinic_id = ? AND revision = ?""",
            (user.id, config.stamp(), price_id, user.clinic_id, revision),
        )
        audit.record(db, user.clinic_id, user.id, "approve_price")


def archive(db: sqlite3.Connection, user: User, price_id: int, archived: bool) -> None:
    get(db, user.clinic_id, price_id)
    db.execute(
        "UPDATE prices SET archived = ? WHERE id = ? AND clinic_id = ?",
        (int(archived), price_id, user.clinic_id),
    )
    if not archived:
        # Back from the archive: a dentist has to look at it again before it answers patients.
        db.execute(
            """UPDATE prices SET approved_by = NULL, approved_at = NULL, revision = revision + 1
               WHERE id = ? AND clinic_id = ?""",
            (price_id, user.clinic_id),
        )
    audit.record(db, user.clinic_id, user.id, "change_price")


def waiting(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    return [row for row in rows if row["approved_by"] is None]


def shared_words(rows: list[sqlite3.Row]) -> list[dict]:
    """Words that belong to two entries in one language: the bot answers neither."""
    found: dict[tuple[str, str], dict] = {}
    for row in rows:
        if row["archived"]:
            continue
        for lang in LANGS:
            for word in word_list(row[f"words_{lang}"]):
                slot = found.setdefault(
                    (lang, normalise(word)), {"lang": lang, "word": word, "names": []}
                )
                if row["name_en"] not in slot["names"]:
                    slot["names"].append(row["name_en"])
    return [slot for slot in found.values() if len(slot["names"]) > 1]


def missing_words(row: sqlite3.Row) -> list[str]:
    return [lang for lang in LANGS if not word_list(row[f"words_{lang}"])]


# ---- CSV -----------------------------------------------------------------------------------


def _safe(cell: str) -> str:
    """A cell that would run as a formula in a spreadsheet gets an apostrophe in front."""
    return "'" + cell if cell.startswith(FORMULA_STARTS) else cell


def _unsafe(cell: str) -> str:
    if len(cell) > 1 and cell[0] == "'" and cell[1].startswith(FORMULA_STARTS):
        return cell[1:]
    return cell


def export_csv(rows: list[sqlite3.Row]) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow(
            [
                _safe(str(value))
                for value in (
                    row["code"],
                    row["unit"],
                    amount_text(row["price_cents"]),
                    *(row[f"name_{lang}"] for lang in LANGS),
                    *(row[f"words_{lang}"] for lang in LANGS),
                )
            ]
        )
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")


def parse_csv(data: bytes) -> tuple[list[tuple[int, Entry]], list[str]]:
    """Read a file. Returns the checked rows with their row numbers, and every problem found."""
    if len(data) > MAX_BYTES:
        return [], [f"The file is larger than {MAX_BYTES // 1024} KB."]
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], ["The file is not UTF-8 text. Save it as CSV (UTF-8) and try again."]
    if "\x00" in text:
        return [], ["This is not a text file."]
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    try:
        table = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error as error:
        return [], [f"The file could not be read as CSV: {error}."]
    if not table:
        return [], ["The file is empty."]
    header = [cell.strip().lower() for cell in table[0]]
    if len(set(header)) != len(header) or set(header) != set(COLUMNS):
        missing = [name for name in COLUMNS if name not in header]
        extra = [name for name in header if name not in COLUMNS]
        parts = []
        if missing:
            parts.append("missing columns: " + ", ".join(missing))
        if extra:
            parts.append("unknown columns: " + ", ".join(extra or ["(repeated name)"]))
        if not parts:
            parts.append("a column name is repeated")
        return [], ["Row 1 (the column names): " + "; ".join(parts) + "."]
    body = [(number, cells) for number, cells in enumerate(table[1:], start=2) if any(cells)]
    if len(body) > MAX_ROWS:
        return [], [f"The file has more than {MAX_ROWS} rows."]
    if not body:
        return [], ["The file has no rows below the column names."]
    problems: list[str] = []
    rows: list[tuple[int, Entry]] = []
    seen: dict[str, int] = {}
    for number, cells in body:
        where = f"Row {number}: "
        if len(cells) != len(header):
            problems.append(f"{where}expected {len(header)} columns but found {len(cells)}.")
            continue
        cell = {name: _unsafe(value.strip()) for name, value in zip(header, cells, strict=True)}
        checked = check(
            cell["code"],
            cell["unit"].lower(),
            cell["price_eur"],
            {lang: cell[f"name_{lang}"] for lang in LANGS},
            {lang: cell[f"words_{lang}"] for lang in LANGS},
            where,
        )
        problems += checked.problems
        if checked.entry is None:
            continue
        key = checked.entry.code.casefold()
        if key in seen:
            problems.append(
                f"{where}the code '{checked.entry.code}' is already in row {seen[key]}."
            )
            continue
        seen[key] = number
        rows.append((number, checked.entry))
    return rows, problems


@dataclass
class ImportResult:
    added: int = 0
    changed: int = 0
    same: int = 0


def import_rows(db: sqlite3.Connection, user: User, rows: list[tuple[int, Entry]]) -> ImportResult:
    """Add new codes and update existing ones by code. Entries not in the file stay as they are.
    An unchanged row is left alone, so its approval stays."""
    result = ImportResult()
    for _, entry in rows:
        existing = db.execute(
            "SELECT * FROM prices WHERE clinic_id = ? AND code = ? COLLATE NOCASE COLLATE NOCASE",
            (user.clinic_id, entry.code),
        ).fetchone()
        if existing is None:
            create(db, user, entry)
            result.added += 1
        elif _differs(existing, entry):
            update(db, user, existing["id"], entry)
            result.changed += 1
        else:
            result.same += 1
    return result


def describe(row: sqlite3.Row) -> str:
    return f"{row['name_en']} ({format_eur(row['price_cents'])})"
