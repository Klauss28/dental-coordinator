"""Finding the clinic's price entries, a language and alarm words in what a patient writes.

Fixed rules, no model. Text is compared without case and accents, on whole words."""

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Match:
    price_id: int
    quantity: int | None  # only a clear number next to the treatment
    phrase: str  # the words that matched, normalised


def match_prices(entries: list[sqlite3.Row], text: str) -> list[Match]:
    """The price entries this text names, longest phrase first come, each entry once."""
    raise NotImplementedError
