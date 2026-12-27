"""Shared template rendering. Jinja escapes everything by default; never use |safe on data."""

from datetime import date, datetime
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from .. import config
from ..cases import STAGES
from ..money import format_eur

# After a successful POST a route redirects to `<page>?done=<key>`; only these texts can show.
DONE = {
    "sent": "Sent to the patient.",
    "saved": "Saved.",
    "discarded": "The draft was discarded.",
    "approved": "Approved.",
    "drafted": "A draft is waiting for your approval.",
    "link": "A new upload link is in a draft. Approve the draft to send it.",
    "withdrawn": "The upload link no longer works.",
    "deleted": "The patient's data was deleted.",
    "imported": "Imported. An entry answers patients after a dentist approves it.",
}
LANGUAGE_NAMES = {"it": "Italian", "fr": "French", "en": "English"}


def _day(value: str | None) -> str:
    return f"{date.fromisoformat(value[:10]):%a %d %b %Y}" if value else "-"


def _time(value: str | None) -> str:
    return f"{datetime.fromisoformat(value):%d %b, %H:%M}" if value else "-"


templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["eur"] = format_eur
templates.env.filters["day"] = _day
templates.env.filters["time"] = _time
templates.env.globals["STAGES"] = STAGES
templates.env.globals["LANGUAGE_NAMES"] = LANGUAGE_NAMES


def page(request: Request, name: str, status_code: int = 200, **context):
    """Render a template. Pass `error=` to show a problem at the top."""
    context.setdefault("notice", DONE.get(request.query_params.get("done", "")))
    context["user"] = getattr(request.state, "user", None)
    context["simulator_on"] = config.simulator_on()
    context["fixed_day"] = config.get("DENTDESK_TODAY")
    return templates.TemplateResponse(request, name, context, status_code=status_code)
