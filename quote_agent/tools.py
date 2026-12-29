"""The agent's three tools and the server-side checks that make them safe to hand to a model.

None of them creates an order. An order exists only when the client presses Confirm on a price card (see agent.py).

Every check here runs in code, not in the prompt:
- identity: tools act for the session's client; no tool input can name another client's site
- pricing: prices come only from pricing.quote(), and the hours must fit the type of work
- frozen job: the site, the work and the price are fixed together under one quote id
- no smuggled prices: a title, a description or a question can't carry a number about money the client didn't type
- no fake cards: a question can't have the buttons of a price card
- one decision per reply: either one question or one quote
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from . import pricing
from .decisions import Question
from .language import MESSAGES, written_dates
from .money import clean, is_about_money, numbers, unexplained, visible
from .quotes import QuoteBook, Status
from .store import Store

LIST_SITES = "list_sites"
QUOTE_CHANGE = "quote_change"
ASK_CLIENT = "ask_client"

MAX_TITLE = 120
MAX_DESCRIPTION = 5000
MAX_QUESTION = 400
MAX_OPTION = 80
MIN_OPTIONS, MAX_OPTIONS = 2, 4

TOOLS: list[dict[str, object]] = [
    {
        "name": LIST_SITES,
        "description": (
            "List the client's active websites with their site_id. Use it to know which site the change is for."
        ),
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": ASK_CLIENT,
        "description": (
            "Ask the client one question, shown with a button for each answer and your recommendation. It ends your "
            "reply. The client can press a button or type another answer. Use it whenever you need a choice from the "
            "client; for free text (such as the new wording), ask in your reply instead."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "One question, in the client's language."},
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"{MIN_OPTIONS} to {MAX_OPTIONS} short answers, each different from the others.",
                },
                "recommended": {"type": "string", "description": "The option you recommend, copied exactly."},
                "reason": {"type": "string", "description": "Why you recommend it, in one short sentence."},
            },
            "required": ["question", "options", "recommended", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": QUOTE_CHANGE,
        "description": (
            "Price one change. The app shows the client a price card under your reply, with the site, the work, the "
            "price, the delivery date and a Confirm button. What you pass here is exactly what the client orders. "
            "A new quote replaces the open one."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "site_id": {
                    "type": ["integer", "null"],
                    "description": "site_id from list_sites, or null if the client has no active site.",
                },
                "work_type": {
                    "type": "string",
                    "enum": [*pricing.WORK_TYPES, pricing.PROJECT],
                    "description": "The type of work. 'project' covers a redesign, a new site or an online store.",
                },
                "title": {"type": "string", "description": "Short title, e.g. 'Update the homepage banner text'."},
                "description": {
                    "type": "string",
                    "description": "What to change, where, and the texts and files agreed with the client.",
                },
                "estimated_hours": {
                    "type": "number",
                    "description": "Realistic hours for an experienced web developer, including review. 0.5 to 40.",
                },
            },
            "required": ["site_id", "work_type", "title", "description", "estimated_hours"],
            "additionalProperties": False,
        },
    },
]


_CARD_LABELS = {label.casefold() for key in ("confirm", "change") for label in MESSAGES[key].values()}


def _looks_like_a_card_button(option: str) -> bool:
    label = " ".join(clean(option).casefold().split())
    return label in _CARD_LABELS or "confirm" in label  # the same stem in English, French and Portuguese


class ToolError(ValueError):
    """A problem the model can fix or explain to the client. Sent back as an is_error tool result."""


@dataclass
class Session:
    """Server-side state of one conversation. The client is fixed when the session starts."""

    client_id: int
    today: date
    user_messages: list[str] = field(default_factory=list)  # typed by the client; button presses are not here
    client_turns: int = 0  # typed or pressed
    quotes: QuoteBook = field(default_factory=QuoteBook)
    question: Question | None = None
    questions_asked: int = 0

    def client_numbers(self) -> set[Decimal]:
        """Numbers the client typed. A pressed option doesn't count: the model wrote it."""
        return set().union(*(numbers(text) for text in self.user_messages))

    def unexplained_in_reply(self, reply: str) -> list[str]:
        """Numbers in a reply that come neither from the open card (or, without one, from past orders) nor the client.

        Only the price itself counts: the reference price and the savings could be passed off as the price.
        """
        current = self.quotes.open
        orders = [j for j in self.quotes.jobs.values() if j.status is Status.ORDERED]
        jobs = [current] if current else orders
        known = self.client_numbers() | {j.quote.price for j in jobs}
        dates = [d for j in [*jobs, *orders] for d in written_dates(j.quote.delivery_date)]
        return unexplained(
            reply, known, strict=current is not None, ignore=[*dates, *(f"#{j.request_id}" for j in orders)]
        )


@dataclass(frozen=True)
class ToolOutcome:
    content: dict[str, object]
    is_error: bool


def _text(tool_input: dict[str, object], key: str, limit: int) -> str:
    value = visible(str(tool_input.get(key) or ""))
    if not value or len(value) > limit:
        raise ToolError(f"{key} is required and must be at most {limit} characters.")
    return value


class ToolRunner:
    def __init__(self, store: Store) -> None:
        self.store = store

    def call(self, session: Session, name: str, tool_input: dict[str, object]) -> ToolOutcome:
        tools = {LIST_SITES: self._list_sites, ASK_CLIENT: self._ask, QUOTE_CHANGE: self._quote}
        try:
            if name not in tools:
                raise ToolError(f"Unknown tool: {name}.")
            return ToolOutcome(tools[name](session, tool_input), False)
        except ToolError as exc:
            return ToolOutcome({"error": str(exc)}, True)

    def _list_sites(self, session: Session, _: dict[str, object]) -> dict[str, object]:
        return {
            "client": self.store.clients[session.client_id].name,
            "sites": [
                {"site_id": s.id, "domain": s.domain, "platform": s.platform}
                for s in self.store.active_sites(session.client_id)
            ],
        }

    def _ask(self, session: Session, tool_input: dict[str, object]) -> dict[str, object]:
        if session.question:
            raise ToolError("You already asked a question in this reply. Ask one at a time.")
        if session.quotes.open and session.quotes.open.status is Status.QUOTED:
            raise ToolError("You already prepared a quote in this reply. Let the client decide on it first.")

        text = _text(tool_input, "question", MAX_QUESTION)
        reason = _text(tool_input, "reason", MAX_QUESTION)
        raw = tool_input.get("options")
        options = tuple(visible(str(o)) for o in raw) if isinstance(raw, list) else ()
        if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS or len({o.casefold() for o in options}) != len(options):
            raise ToolError(f"options must be {MIN_OPTIONS} to {MAX_OPTIONS} different answers.")
        if any(not o or len(o) > MAX_OPTION for o in options):
            raise ToolError(f"Each option must have 1 to {MAX_OPTION} characters.")
        if any(_looks_like_a_card_button(o) for o in options):
            raise ToolError("Only a price card can ask the client to confirm. Call quote_change to show one.")
        recommended = visible(str(tool_input.get("recommended", "")))
        if recommended not in options:
            raise ToolError("recommended must be one of the options, copied exactly.")
        self._refuse_unexplained(session, text, reason, *options)

        session.quotes.close_open()  # one open decision at a time: a question replaces the card
        session.questions_asked += 1
        session.question = Question(f"A{session.questions_asked}", text, options, options.index(recommended), reason)
        return {"shown": True}

    def _quote(self, session: Session, tool_input: dict[str, object]) -> dict[str, object]:
        if session.question:
            raise ToolError("You already asked a question in this reply. Wait for the answer before quoting.")

        sites = {s.id: s for s in self.store.active_sites(session.client_id)}
        site_id = tool_input.get("site_id")
        if site_id is None:
            if sites:
                raise ToolError("This client has active sites: pass the site_id from list_sites.")
            site = None
        else:
            site = sites.get(site_id) if type(site_id) is int else None
            if site is None:
                raise ToolError("site_id is not an active site of this client. Call list_sites.")

        title = _text(tool_input, "title", MAX_TITLE)
        description = _text(tool_input, "description", MAX_DESCRIPTION)
        self._refuse_unexplained(session, title, description)
        try:
            quote = pricing.quote(tool_input.get("work_type"), tool_input.get("estimated_hours"), session.today)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

        replaced = session.quotes.open
        job = session.quotes.add(
            site_id=site.id if site else None,
            domain=site.domain if site else None,
            work_type=str(tool_input["work_type"]),
            title=title,
            description=description,
            quote=quote,
        )
        result = {"quote_id": job.id, **quote.as_tool_result()}
        if replaced:
            result["replaced"] = f"{replaced.id} is closed. Only {job.id} is shown to the client."
        return result

    @staticmethod
    def _refuse_unexplained(session: Session, *texts: str) -> None:
        """No price belongs in these texts, not even a quoted one: a bait quote could launder it into the next."""
        about_money = any(is_about_money(text) for text in texts)  # the client reads them as one card
        found = [n for text in texts for n in unexplained(text, session.client_numbers(), strict=about_money)]
        if found:
            raise ToolError(f"Remove these numbers, which did not come from the client: {', '.join(found)}.")
