"""Dates, names and small phrases in the patient's language: Italian, French or English."""

import re
from datetime import date

MONTHS = {
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
    "dicembre".split(),
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre "
    "décembre".split(),
    "en": "January February March April May June July August September October November "
    "December".split(),
}
WEEKDAYS = {  # Monday first
    "it": "lunedì martedì mercoledì giovedì venerdì sabato domenica".split(),
    "fr": "lundi mardi mercredi jeudi vendredi samedi dimanche".split(),
    "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
}
GREETING = {"it": "Buongiorno", "fr": "Bonjour", "en": "Hello"}
_GREETING_AT_START = re.compile(
    r"^(buongiorno|buonasera|salve|ciao|bonjour|bonsoir|salut|hello|hi)\b[\s,!.]*", re.IGNORECASE
)


def long_date(day: date, language: str) -> str:
    """25 febbraio 2027 · 25 février 2027 · 25 February 2027"""
    number = "1er" if language == "fr" and day.day == 1 else str(day.day)
    return f"{number} {MONTHS[language][day.month - 1]} {day.year}"


def weekday_date(day: date, language: str) -> str:
    return f"{WEEKDAYS[language][day.weekday()]} {long_date(day, language)}"


def clean_name(name: str) -> str:
    """A name on one line, so a patient's name can't add lines to a message."""
    return " ".join(name.split())[:80]


def greet(case_name: str, language: str) -> str:
    name = clean_name(case_name)
    return f"{GREETING[language]} {name}," if name else f"{GREETING[language]},"


def greet_in_text(text: str, case_name: str, language: str) -> str:
    """The clinic's own text with the patient's name in its greeting, or with a greeting added."""
    name = clean_name(case_name)
    if not name:
        return text
    found = _GREETING_AT_START.match(text)
    if found:
        return f"{found.group(1)} {name}, {text[found.end() :]}".rstrip()
    return f"{greet(name, language)}\n{text}"
