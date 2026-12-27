"""Settings. Everything comes from environment variables, read when needed."""

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Europe/Tirane")
DEFAULT_PORT = 8050


def get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def db_path() -> Path:
    return Path(get("DENTDESK_DB", "data/dentdesk.db"))


def files_dir() -> Path:
    """Where X-rays are kept. Never inside the package, so never served as a static file."""
    chosen = get("DENTDESK_FILES")
    return Path(chosen) if chosen else db_path().with_suffix(".files")


def media_dir() -> Path:
    """Stand-in for WhatsApp's media server: made-up pictures, one file per media ID."""
    chosen = get("DENTDESK_MEDIA")
    return Path(chosen) if chosen else Path(__file__).parent / "demo_media"


def base_url() -> str:
    """The address patients use, for the private upload link and the privacy notice."""
    return get("DENTDESK_BASE_URL", f"http://127.0.0.1:{DEFAULT_PORT}").rstrip("/")


def allowed_hosts() -> set[str]:
    extra = {host.strip().lower() for host in get("DENTDESK_HOSTS").split(",") if host.strip()}
    return {"127.0.0.1", "localhost"} | extra


def simulator_on() -> bool:
    """The page that plays the patient's phone. Only for demos and tests."""
    return get("DENTDESK_SIMULATOR") == "1"


def now() -> datetime:
    """The time in Tirana. DENTDESK_TODAY fixes the day and keeps the clock."""
    moment = datetime.now(TIMEZONE)
    fixed = get("DENTDESK_TODAY")
    if fixed:
        moment = datetime.combine(date.fromisoformat(fixed), moment.time(), TIMEZONE)
    return moment


def stamp() -> str:
    return now().isoformat(timespec="seconds")


def today() -> date:
    return now().date()
