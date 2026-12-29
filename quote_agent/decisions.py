"""What the client decides with a button: one question at a time, with a recommendation.

The model writes questions; the code writes the price card. The card is the only thing that can become an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .language import format_date, format_money, message
from .quotes import QuotedJob

CONFIRM, CHANGE = 0, 1  # the options of a price card


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    options: tuple[str, ...]
    recommended: int
    reason: str


@dataclass(frozen=True)
class Decision:
    """One set of buttons under the chat.

    The heading and the row labels are written by the code; every other text may come from the model, so whoever draws
    this must show it as plain text.
    """

    id: str
    kind: Literal["question", "quote"]
    heading: str
    rows: tuple[tuple[str, str], ...]
    options: tuple[str, ...]
    recommended: int | None
    recommendation: str


def question_decision(q: Question, lang: str) -> Decision:
    label = message("question", lang)
    return Decision(q.id, "question", label, ((label, q.text),), q.options, q.recommended, q.reason)


def quote_decision(job: QuotedJob, lang: str) -> Decision:
    """The price card. Every amount and date comes from the quote, never from the model."""
    q = job.quote
    values = {
        "work": job.title,
        "details": job.description,
        "site": job.domain or "-",
        "price": format_money(q.price, lang),
        "reference": format_money(q.reference_price, lang),
        "savings": format_money(q.savings, lang),
        "delivery": format_date(q.delivery_date, lang),
    }
    rows = tuple((message(key, lang), value) for key, value in values.items())
    options = (message("confirm", lang), message("change", lang))
    # No recommended button: the code tells the client what to check, it doesn't push the sale.
    return Decision(job.id, "quote", message("card", lang), rows, options, None, message("card_advice", lang))
