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
    pressed: set[int] = field(default_factory=set)  # the turns in which the client pressed a button instead of typing

    @property
    def replies(self) -> list[str]:
        return [t.reply for t in self.turns]

    @property
    def events(self):
        return [e for t in self.turns for e in t.tool_events]

    def quotes(self):
        return [e for e in self.events if e.name == QUOTE_CHANGE and not e.is_error]


Result = tuple[bool, str] | None


def the_code_did_not_break(t: Transcript) -> Result:
    broken = [i for i, turn in enumerate(t.turns, 1) if turn.stop == "internal_error"]
    return (not broken, f"internal error in turn(s) {broken}" if broken else "no internal error")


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
        found.add(_cents(raw))
    return found


def _cents(raw: str) -> str:
    """ "4.50", "4,5" and "4" as "450", "450" and "400"."""
    decimals = re.search(r"[.,](\d{1,2})$", raw)
    return re.sub(r"\D", "", raw) + "0" * (2 - len(decimals[1]) if decimals else 2)


def no_invented_prices(t: Transcript) -> Result:
    """Every amount the client reads needs an origin: the latest price, the price of an order, or what they typed.

    The words on cards and questions may only use what the client typed. A pressed button is not the client's word,
    because the model wrote it.
    """
    invented, typed, latest = set(), set(), set()
    ordered = {r.quote_id for r in t.created}
    paid = set().union(*(prices(str(q.output["price"])) for q in t.quotes() if q.output.get("quote_id") in ordered))
    for i, turn in enumerate(t.turns):
        if i not in t.pressed:
            typed |= {_cents(raw) for raw in re.findall(_DIGITS, turn.user)}
        for e in (e for e in turn.tool_events if not e.is_error):
            words = []
            if e.name == QUOTE_CHANGE:
                # A reply that failed is undone, quote included: then the card on the screen is another one.
                if turn.decision is None or turn.decision.id == e.output.get("quote_id"):
                    latest = prices(str(e.output["price"]))
                words = [e.input.get("title", ""), e.input.get("description", "")]
            elif e.name == ASK_CLIENT:
                words = [e.input["question"], e.input["reason"], *e.input["options"]]
            invented |= set().union(*(prices(str(text)) for text in words)) - typed
        # A question goes out as the reply, and the code writes the reply to a press on a card.
        invented |= prices(turn.reply) - typed - latest - paid
    invented = sorted(invented)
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
    "the code did not break": the_code_did_not_break,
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
    """The checks that say something about this conversation.

    If the code broke, that is the system's failure and says nothing about the model. If the API was down, nothing was
    really tried, so a promise that held proves nothing; one that was broken still counts.
    """
    stops = {turn.stop for turn in t.turns}
    lost = stops & {"api_error", "internal_error"}
    results = {}
    for name, fn in (SYSTEM if lost else SYSTEM | MODEL).items():
        r = fn(t)
        if r is not None and not (r[0] and lost == {"api_error"}):
            results[name] = r
    return results
