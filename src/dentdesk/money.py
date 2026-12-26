"""Amounts are whole euro cents. A float in a sum is a bug."""

import re
from decimal import Decimal, InvalidOperation

MAX_CENTS = 100_000_00


def format_eur(cents: int, language: str = "en") -> str:
    """450 € in Italian, 1 200 € in French, €1,200 in English. Cents only when there are any."""
    whole, rest = divmod(cents, 100)
    grouped = f"{whole:,}"
    if language == "it":
        text = grouped.replace(",", ".") + (f",{rest:02d}" if rest else "")
        return f"{text} €"
    if language == "fr":
        text = grouped.replace(",", "\u202f") + (f",{rest:02d}" if rest else "")
        return f"{text} €"
    return f"€{grouped}" + (f".{rest:02d}" if rest else "")


def whole_number(text: str, low: int, high: int) -> int | None:
    """What a person types in a number field, or None when it is not a number in this range."""
    value = text.strip()
    if not re.fullmatch(r"[0-9]{1,6}", value) or not low <= int(value) <= high:
        return None
    return int(value)


def parse_eur(text: str) -> int | None:
    """What a person types: 450, 450.50, 450,50, 1.200 or 1,200.00. None when it is unclear."""
    value = re.sub(r"[\s€]", "", text)
    if not re.fullmatch(r"[0-9][0-9.,]*", value):
        return None
    if re.fullmatch(r"[1-9]\d{0,2}([.,]\d{3})+", value):
        value = re.sub(r"[.,]", "", value)
    elif match := re.fullmatch(r"([\d.,]*?)[.,](\d{1,2})", value):
        whole = match.group(1)
        if not re.fullmatch(r"\d+|[1-9]\d{0,2}([.,]\d{3})+", whole):
            return None
        value = re.sub(r"[.,]", "", whole) + "." + match.group(2)
    elif not value.isdigit():
        return None
    try:
        cents = int(Decimal(value) * 100)
    except InvalidOperation:
        return None
    return cents if cents <= MAX_CENTS else None
