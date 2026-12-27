"""SQLite connection and schema. The schema is the contract between the parts.

Rules for every part:
- Functions that write do not commit. The caller wraps the whole action in `with db:`.
- Every table with patient data carries clinic_id, and the pair (case_id, clinic_id) must exist.
- The triggers at the end are the last line of defence for "nothing is sent without approval".
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

from . import config

SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS clinics (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,              -- in the address of the privacy notice
  name TEXT NOT NULL,
  city TEXT NOT NULL,
  email TEXT NOT NULL DEFAULT '',         -- for privacy requests
  wa_number_id TEXT NOT NULL UNIQUE,      -- WhatsApp's ID of the clinic's number
  auto_prices INTEGER NOT NULL DEFAULT 1 CHECK (auto_prices IN (0, 1)),
  xray_by TEXT NOT NULL DEFAULT 'link' CHECK (xray_by IN ('link', 'chat')),
  retention_months INTEGER NOT NULL DEFAULT 24 CHECK (retention_months BETWEEN 1 AND 240)
);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('dentist', 'desk')),
  password_hash TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_failures (
  username TEXT PRIMARY KEY COLLATE NOCASE,
  failures INTEGER NOT NULL,
  locked_until TEXT
);

-- A patient and their case are one row: a patient who comes back continues the same case.
CREATE TABLE IF NOT EXISTS cases (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  phone TEXT NOT NULL,                    -- digits only
  name TEXT NOT NULL DEFAULT '',
  language TEXT NOT NULL DEFAULT 'en' CHECK (language IN ('it', 'fr', 'en')),
  stage TEXT NOT NULL DEFAULT 'new' CHECK (stage IN
    ('new', 'collecting', 'quote', 'sent', 'booked', 'aftercare', 'closed')),
  urgent INTEGER NOT NULL DEFAULT 0 CHECK (urgent IN (0, 1)),
  needs_desk INTEGER NOT NULL DEFAULT 0 CHECK (needs_desk IN (0, 1)),
  desk_reason TEXT NOT NULL DEFAULT '',
  travel_text TEXT NOT NULL DEFAULT '',   -- when they want to come, in their words
  arrive_on TEXT,                         -- the trip, entered by the desk
  leave_on TEXT,
  consent_at TEXT,                        -- NULL: no consent, or taken back
  consent_version TEXT,
  consent_source TEXT CHECK (consent_source IN ('chat', 'upload', 'desk')),
  asked_before INTEGER NOT NULL DEFAULT 0, -- questions up to this message were used up
  created_at TEXT NOT NULL,
  last_in_at TEXT,                        -- last message from the patient
  UNIQUE (clinic_id, phone),
  UNIQUE (id, clinic_id)
);
CREATE TABLE IF NOT EXISTS prices (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  code TEXT NOT NULL,
  name_it TEXT NOT NULL,
  name_fr TEXT NOT NULL,
  name_en TEXT NOT NULL,
  unit TEXT NOT NULL CHECK (unit IN ('tooth', 'arch', 'visit', 'item')),
  price_cents INTEGER NOT NULL CHECK (price_cents > 0),
  words_it TEXT NOT NULL DEFAULT '',      -- what patients call it, separated by commas
  words_fr TEXT NOT NULL DEFAULT '',
  words_en TEXT NOT NULL DEFAULT '',
  revision INTEGER NOT NULL DEFAULT 1,
  approved_by INTEGER REFERENCES users(id),
  approved_at TEXT,
  archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
  UNIQUE (clinic_id, code),
  UNIQUE (id, clinic_id)
);
-- What the patient asked for, found by the words of the price folder.
CREATE TABLE IF NOT EXISTS wishes (
  case_id INTEGER NOT NULL,
  clinic_id INTEGER NOT NULL,
  price_id INTEGER NOT NULL,
  quantity INTEGER CHECK (quantity IS NULL OR quantity BETWEEN 1 AND 32),  -- NULL: not said
  PRIMARY KEY (case_id, price_id),
  FOREIGN KEY (case_id, clinic_id) REFERENCES cases(id, clinic_id) ON DELETE CASCADE,
  FOREIGN KEY (price_id, clinic_id) REFERENCES prices(id, clinic_id)
);
CREATE TABLE IF NOT EXISTS quotes (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL,
  case_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'replaced')),
  note TEXT NOT NULL DEFAULT '',          -- the dentist's words to the patient
  valid_until TEXT,
  created_at TEXT NOT NULL,
  approved_by INTEGER REFERENCES users(id),
  approved_at TEXT,
  CHECK (status != 'approved' OR approved_by IS NOT NULL),
  UNIQUE (case_id, version),
  UNIQUE (id, case_id),
  FOREIGN KEY (case_id, clinic_id) REFERENCES cases(id, clinic_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS quote_lines (
  id INTEGER PRIMARY KEY,
  quote_id INTEGER NOT NULL REFERENCES quotes(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  description TEXT NOT NULL,              -- in the patient's language
  quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity BETWEEN 1 AND 99),
  unit_price_cents INTEGER CHECK (unit_price_cents IS NULL OR unit_price_cents >= 0)
                                          -- NULL: the dentist still has to enter it
);
CREATE TABLE IF NOT EXISTS visits (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL,
  case_id INTEGER NOT NULL,
  starts_at TEXT NOT NULL,
  minutes INTEGER NOT NULL DEFAULT 60 CHECK (minutes BETWEEN 10 AND 600),
  purpose TEXT NOT NULL CHECK (purpose IN ('first', 'treatment', 'check')),
  status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'cancelled')),
  event_id TEXT,                          -- ID given by the calendar
  UNIQUE (id, case_id),
  FOREIGN KEY (case_id, clinic_id) REFERENCES cases(id, clinic_id) ON DELETE CASCADE
);
-- Stand-in for Google Calendar. A title holds the case number and nothing about the patient.
CREATE TABLE IF NOT EXISTS calendar_events (
  id TEXT PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  title TEXT NOT NULL,
  starts_at TEXT NOT NULL,
  ends_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aftercare_rules (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  days_after INTEGER NOT NULL CHECK (days_after BETWEEN 1 AND 730),
  text_it TEXT NOT NULL,
  text_fr TEXT NOT NULL,
  text_en TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  UNIQUE (id, clinic_id)
);
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL,
  case_id INTEGER NOT NULL,
  rule_id INTEGER NOT NULL,
  due_on TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'waiting'
    CHECK (status IN ('waiting', 'drafted', 'sent', 'cancelled')),
  UNIQUE (case_id, rule_id, due_on),
  UNIQUE (id, case_id),
  FOREIGN KEY (case_id, clinic_id) REFERENCES cases(id, clinic_id) ON DELETE CASCADE,
  FOREIGN KEY (rule_id, clinic_id) REFERENCES aftercare_rules(id, clinic_id)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL,
  case_id INTEGER NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
  kind TEXT NOT NULL DEFAULT 'chat'
    CHECK (kind IN ('chat', 'price', 'quote', 'visits', 'reminder')),
  author TEXT NOT NULL CHECK (author IN ('patient', 'bot', 'person')),
  text TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('received', 'draft', 'sent', 'discarded')),
  note TEXT NOT NULL DEFAULT '',          -- for the desk only: why a person is needed
  quote_id INTEGER,
  reminder_id INTEGER,
  external_id TEXT UNIQUE,                -- WhatsApp message ID
  created_at TEXT NOT NULL,
  approved_by INTEGER REFERENCES users(id),
  sent_at TEXT,
  CHECK ((direction = 'in') = (status = 'received')),
  CHECK ((direction = 'in') = (author = 'patient')),
  CHECK ((kind = 'quote') = (quote_id IS NOT NULL)),
  CHECK ((kind = 'reminder') = (reminder_id IS NOT NULL)),
  UNIQUE (id, case_id),
  FOREIGN KEY (case_id, clinic_id) REFERENCES cases(id, clinic_id) ON DELETE CASCADE,
  FOREIGN KEY (quote_id, case_id) REFERENCES quotes(id, case_id),
  FOREIGN KEY (reminder_id, case_id) REFERENCES reminders(id, case_id)
);
-- Which approved price entries a price answer stands on.
CREATE TABLE IF NOT EXISTS message_prices (
  message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  price_id INTEGER NOT NULL REFERENCES prices(id),
  revision INTEGER NOT NULL,
  quantity INTEGER,
  PRIMARY KEY (message_id, price_id)
);
-- Stand-in for WhatsApp's sending side: exactly what reached the patient's phone.
CREATE TABLE IF NOT EXISTS deliveries (
  id INTEGER PRIMARY KEY,
  message_id INTEGER NOT NULL UNIQUE,
  case_id INTEGER NOT NULL,
  phone TEXT NOT NULL,
  text TEXT NOT NULL,
  sent_at TEXT NOT NULL,
  FOREIGN KEY (message_id, case_id) REFERENCES messages(id, case_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL,
  case_id INTEGER NOT NULL,
  message_id INTEGER,
  source TEXT NOT NULL CHECK (source IN ('chat', 'link')),
  stored_name TEXT NOT NULL UNIQUE,       -- random, inside config.files_dir()
  media_type TEXT NOT NULL CHECK (media_type IN ('image/jpeg', 'image/png')),
  size INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY (case_id, clinic_id) REFERENCES cases(id, clinic_id) ON DELETE CASCADE,
  FOREIGN KEY (message_id, case_id) REFERENCES messages(id, case_id)
);
CREATE TABLE IF NOT EXISTS upload_links (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL,
  case_id INTEGER NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1)),
  uploads INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY (case_id, clinic_id) REFERENCES cases(id, clinic_id) ON DELETE CASCADE
);
-- Who did what. Case numbers only: this list outlives a deleted patient.
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY,
  clinic_id INTEGER NOT NULL REFERENCES clinics(id),
  user_id INTEGER REFERENCES users(id),
  action TEXT NOT NULL,
  case_id INTEGER,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_case ON messages (case_id, id);
CREATE INDEX IF NOT EXISTS files_by_case ON files (case_id);
CREATE INDEX IF NOT EXISTS activity_by_clinic ON activity (clinic_id, id);

-- Guards. A message is born as a draft and is sent by changing its status, never directly.
CREATE TRIGGER IF NOT EXISTS message_not_born_sent BEFORE INSERT ON messages
WHEN NEW.status = 'sent' OR NEW.approved_by IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'a message starts as a draft'); END;

CREATE TRIGGER IF NOT EXISTS message_send_needs_approval BEFORE UPDATE ON messages
WHEN NEW.status = 'sent' AND OLD.status != 'sent'
BEGIN
  SELECT RAISE(ABORT, 'only a draft can be sent') WHERE OLD.status != 'draft';
  SELECT RAISE(ABORT, 'no approval') WHERE NEW.approved_by IS NULL AND NEW.kind != 'price';
  SELECT RAISE(ABORT, 'the approver is not from this clinic') WHERE NEW.approved_by IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = NEW.approved_by
      AND u.clinic_id = NEW.clinic_id AND u.active = 1);
  SELECT RAISE(ABORT, 'a dentist has to approve this quote') WHERE NEW.kind = 'quote'
    AND NOT EXISTS (SELECT 1 FROM users u JOIN quotes q ON q.id = NEW.quote_id
      WHERE u.id = NEW.approved_by AND u.role = 'dentist' AND q.status = 'approved');
  SELECT RAISE(ABORT, 'automatic prices are off') WHERE NEW.approved_by IS NULL
    AND (SELECT auto_prices FROM clinics WHERE id = NEW.clinic_id) = 0;
  SELECT RAISE(ABORT, 'no approved price behind this answer') WHERE NEW.approved_by IS NULL
    AND (NOT EXISTS (SELECT 1 FROM message_prices WHERE message_id = NEW.id)
      OR EXISTS (SELECT 1 FROM message_prices mp JOIN prices p ON p.id = mp.price_id
        WHERE mp.message_id = NEW.id AND (p.approved_by IS NULL OR p.archived = 1
          OR p.revision != mp.revision OR p.clinic_id != NEW.clinic_id)));
END;

CREATE TRIGGER IF NOT EXISTS message_sent_is_final BEFORE UPDATE ON messages
WHEN OLD.status = 'sent'
BEGIN SELECT RAISE(ABORT, 'a sent message cannot change'); END;

CREATE TRIGGER IF NOT EXISTS delivery_matches_message BEFORE INSERT ON deliveries
WHEN NOT EXISTS (SELECT 1 FROM messages m JOIN cases c ON c.id = m.case_id
  WHERE m.id = NEW.message_id AND m.status = 'sent' AND m.text = NEW.text AND c.phone = NEW.phone)
BEGIN SELECT RAISE(ABORT, 'only the approved text goes out'); END;

CREATE TRIGGER IF NOT EXISTS delivery_is_final BEFORE UPDATE ON deliveries
BEGIN SELECT RAISE(ABORT, 'a delivery cannot change'); END;

CREATE TRIGGER IF NOT EXISTS price_born_unapproved BEFORE INSERT ON prices
WHEN NEW.approved_by IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'a price entry starts without approval'); END;

CREATE TRIGGER IF NOT EXISTS price_approval_by_dentist BEFORE UPDATE OF approved_by ON prices
WHEN NEW.approved_by IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users u
  WHERE u.id = NEW.approved_by AND u.clinic_id = NEW.clinic_id AND u.role = 'dentist'
    AND u.active = 1)
BEGIN SELECT RAISE(ABORT, 'a dentist has to approve prices'); END;

CREATE TRIGGER IF NOT EXISTS price_change_drops_approval AFTER UPDATE OF
  code, name_it, name_fr, name_en, unit, price_cents, words_it, words_fr, words_en ON prices
WHEN OLD.code != NEW.code OR OLD.name_it != NEW.name_it OR OLD.name_fr != NEW.name_fr
  OR OLD.name_en != NEW.name_en OR OLD.unit != NEW.unit OR OLD.price_cents != NEW.price_cents
  OR OLD.words_it != NEW.words_it OR OLD.words_fr != NEW.words_fr OR OLD.words_en != NEW.words_en
BEGIN
  UPDATE prices SET approved_by = NULL, approved_at = NULL, revision = OLD.revision + 1
  WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS quote_approved_is_final BEFORE UPDATE ON quotes
WHEN OLD.status = 'approved' AND NEW.status != 'replaced'
BEGIN SELECT RAISE(ABORT, 'an approved quote cannot change'); END;

CREATE TRIGGER IF NOT EXISTS quote_line_change_needs_draft BEFORE UPDATE ON quote_lines
WHEN (SELECT status FROM quotes WHERE id = OLD.quote_id) != 'draft'
BEGIN SELECT RAISE(ABORT, 'an approved quote cannot change'); END;

CREATE TRIGGER IF NOT EXISTS quote_line_add_needs_draft BEFORE INSERT ON quote_lines
WHEN (SELECT status FROM quotes WHERE id = NEW.quote_id) != 'draft'
BEGIN SELECT RAISE(ABORT, 'an approved quote cannot change'); END;

-- Deleting a whole case still works: the quote is gone before its lines, so nothing matches.
CREATE TRIGGER IF NOT EXISTS quote_line_removal_needs_draft BEFORE DELETE ON quote_lines
WHEN (SELECT status FROM quotes WHERE id = OLD.quote_id) != 'draft'
BEGIN SELECT RAISE(ABORT, 'an approved quote cannot change'); END;
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the database and make sure the schema is there."""
    target = Path(path) if path else config.db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA secure_delete = ON")  # a deleted patient leaves nothing in the file
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 1:
        _add_asked_before(conn)
    if version != SCHEMA_VERSION:
        # One transaction: all or nothing, and one write to the disk instead of fifty.
        conn.executescript(
            f"BEGIN IMMEDIATE;{SCHEMA}PRAGMA user_version = {SCHEMA_VERSION};COMMIT;"
        )
    return conn


def _add_asked_before(conn: sqlite3.Connection) -> None:
    """Version 2 has one more column in `cases`. Takes the lock first: two may start at once."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if "asked_before" not in {row["name"] for row in conn.execute("PRAGMA table_info(cases)")}:
            conn.execute("ALTER TABLE cases ADD COLUMN asked_before INTEGER NOT NULL DEFAULT 0")


def begin(db: sqlite3.Connection) -> None:
    """Take the write lock first, inside `with db:`, so a check and its write can't be split."""
    db.execute("BEGIN IMMEDIATE")


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one connection per request. Write inside `with db:`."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
