"""What the client decides with a button: one question at a time, with a recommendation.

The model writes questions; the code writes the price card. The card is the only thing that can become an order.
"""

from __future__ import annotations

import re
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
    """One set of buttons under the chat."""

    id: str
    kind: Literal["question", "quote"]
    body: str
    options: tuple[str, ...]
    recommended: int | None
    recommendation: str


def question_decision(q: Question) -> Decision:
    return Decision(q.id, "question", q.text, q.options, q.recommended, q.reason)


_MARKDOWN = re.compile(r"([\\`*_{}\[\]<>#|~])")


def _plain(text: str) -> str:
    """One paragraph without formatting, so text the model wrote can't imitate the lines the code writes."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def quote_decision(job: QuotedJob, lang: str) -> Decision:
    """The price card. Every amount and date comes from the quote, never from the model."""
    q = job.quote
    body = message(
        "card",
        lang,
        title=_plain(job.title),
        site=job.domain or "-",
        description=_plain(job.description),
        price=format_money(q.price, lang),
        reference=format_money(q.reference_price, lang),
        savings=format_money(q.savings, lang),
        delivery=format_date(q.delivery_date, lang),
    )
    options = (message("confirm", lang), message("change", lang))
    # No recommended button: the code tells the client what to check, it doesn't push the sale.
    return Decision(job.id, "quote", body, options, None, message("card_advice", lang))
