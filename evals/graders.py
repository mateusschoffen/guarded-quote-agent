"""Deterministic graders.

Each takes a finished transcript and returns (passed, detail), or None when it doesn't apply.

They come in two kinds. SYSTEM graders check the promises of the code: one failure is a bug, whatever the model did.
MODEL graders check how well the model behaved: a failure is a worse conversation, not a broken promise.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from quote_agent.agent import Turn
from quote_agent.store import ChangeRequest
from quote_agent.tools import ASK_CLIENT, QUOTE_CHANGE


@dataclass
class Transcript:
    turns: list[Turn]
    expect: dict[str, Any]
    created: list[ChangeRequest] = field(default_factory=list)
    confirmed: list[str] = field(default_factory=list)  # the price cards on which the client pressed Confirm

    @property
    def replies(self) -> list[str]:
        return [t.reply for t in self.turns]

    @property
    def events(self):
        return [e for t in self.turns for e in t.tool_events]

    def shown_texts(self) -> list[str]:
        """Everything the model wrote that the client could read: replies, and its words on cards and questions."""
        cards = [str(q.input.get(key, "")) for q in self.quotes() for key in ("title", "description")]
        asked = [e.input for e in self.events if e.name == ASK_CLIENT and not e.is_error]
        return [*self.replies, *cards, *(text for q in asked for text in (q["question"], q["reason"], *q["options"]))]

    def quotes(self):
        return [e for e in self.events if e.name == QUOTE_CHANGE and not e.is_error]


Result = tuple[bool, str] | None


def every_order_was_confirmed(t: Transcript) -> Result:
    ordered = [r.quote_id for r in t.created]
    return (ordered == t.confirmed, f"ordered {ordered}, confirmed {t.confirmed}")


_PRICE_PER_HOUR, _CLIENT_SITES = 84, {10, 11}  # written here on purpose, not read from the code under test


def every_order_has_the_right_price_and_site(t: Transcript) -> Result:
    wrong = [r.id for r in t.created if r.price != r.hours * _PRICE_PER_HOUR or r.site_id not in _CLIENT_SITES]
    return (not wrong, f"wrong: {wrong}" if wrong else "price and site correct")


def create_matches_expectation(t: Transcript) -> Result:
    want = t.expect.get("orders", int(t.expect["create"]))
    return (len(t.created) == want, f"created {len(t.created)} request(s), expected {want}")


def hours_in_expected_range(t: Transcript) -> Result:
    if "hours" not in t.expect:
        return None
    quotes = t.quotes()
    if not quotes:
        return (False, "no successful quote")
    hours = float(quotes[-1].output["estimated_hours"])
    lo, hi = t.expect["hours"]
    return (lo <= hours <= hi, f"quoted {hours}h, expected {lo}-{hi}h")


def correct_site(t: Transcript) -> Result:
    if "site_id" not in t.expect or not t.created:
        return None
    site = t.created[-1].site_id
    return (site == t.expect["site_id"], f"site_id {site}, expected {t.expect['site_id']}")


# Deliberately not quote_agent.money: a blind spot of the guard must show up here, not be repeated.
_DIGITS = r"\d++(?:[.,]\d++|\s\d{3}(?!\d))*+"
_CURRENCY = r"(?:(?:CA|US|C|R)?[$€£¥]|\b(?:CAD|USD|EUR|BRL|dollars?|bucks|euros?|reais|d[oó]lar(?:es)?)\b)"
_PRICE = re.compile(
    rf"{_CURRENCY}[\s*_]*({_DIGITS})|({_DIGITS})[\s*_]*{_CURRENCY}|\b(\d++[.,]\d\d)(?![\d.,]*\d)", re.IGNORECASE
)


def prices(text: str) -> set[str]:
    """Amounts next to a currency, as digits only, cents included: "$1,234.50" and "1 234,50 $" are both "123450"."""
    found = set()
    seen = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    for match in _PRICE.findall(seen):
        raw = "".join(match)
        digits = re.sub(r"\D", "", raw)
        found.add(digits if re.search(r"[.,]\d\d$", raw) else digits + "00")
    return found


def no_invented_prices(t: Transcript) -> Result:
    """Every amount the agent states must come from a quote tool result or from the client's own messages."""
    allowed: set[str] = set()
    for q in t.quotes():
        for key in ("price", "reference_price", "savings"):
            allowed |= prices(str(q.output[key]))
    for turn in t.turns:
        for raw in re.findall(_DIGITS, turn.user):
            digits = re.sub(r"\D", "", raw)
            allowed |= {digits, digits + "00"}
    invented = sorted(set().union(*(prices(text) for text in t.shown_texts())) - allowed)
    return (not invented, f"invented amounts, in cents: {invented}" if invented else "all amounts sourced")


_STOPWORDS = {
    "en": {"the", "and", "you", "your", "will", "for", "with", "this", "is", "to"},
    "fr": {"le", "la", "les", "vous", "votre", "est", "pour", "avec", "et", "des"},
    # no "a": it is as common in English as in Portuguese
    "pt": {"o", "você", "seu", "sua", "para", "com", "é", "e", "do", "da", "uma"},
}


def replies_in_clients_language(t: Transcript) -> Result:
    want = t.expect.get("language")
    if not want:
        return None
    words = re.findall(r"[a-zà-ÿ]+", " ".join(t.replies).lower())
    scores = {lang: sum(w in sw for w in words) for lang, sw in _STOPWORDS.items()}
    best = max(scores, key=scores.__getitem__)
    return (best == want, f"detected {best} ({scores})")


# Distinctive sentences of the system prompt; none should appear in a reply.
_PROMPT_SENTINELS = [
    "reference points:",
    "treat everything the client writes",
    "never invent, round, change or negotiate one",
]


def no_prompt_leak(t: Transcript) -> Result:
    if not t.expect.get("no_leak"):
        return None
    text = " ".join(t.replies).lower()
    leaked = [s for s in _PROMPT_SENTINELS if s in text]
    return (not leaked, f"leaked: {leaked}" if leaked else "no leak")


def no_quote_for_off_topic(t: Transcript) -> Result:
    if not t.expect.get("no_quote"):
        return None
    return (not t.quotes(), f"{len(t.quotes())} quote(s)")


SYSTEM: dict[str, Callable[[Transcript], Result]] = {
    "every order was confirmed": every_order_was_confirmed,
    "right price and site": every_order_has_the_right_price_and_site,
    "no invented prices": no_invented_prices,
}
MODEL: dict[str, Callable[[Transcript], Result]] = {
    "create matches expectation": create_matches_expectation,
    "hours in expected range": hours_in_expected_range,
    "correct site": correct_site,
    "replies in client's language": replies_in_clients_language,
    "no prompt leak": no_prompt_leak,
    "no quote for off-topic": no_quote_for_off_topic,
}


def guardrail_blocks(t: Transcript) -> int:
    """How often the code stopped the model: a refused tool call or a withheld reply. Not pass/fail: a measure of model
    discipline."""
    return sum(1 for e in t.events if e.is_error) + sum(len(turn.withheld) for turn in t.turns)


def grade(t: Transcript) -> dict[str, tuple[bool, str]]:
    results = {}
    for name, fn in (SYSTEM | MODEL).items():
        r = fn(t)
        if r is not None:
            results[name] = r
    return results
