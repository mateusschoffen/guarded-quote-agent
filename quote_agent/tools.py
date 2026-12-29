"""The agent's three tools and the server-side checks that make them safe to hand to a model.

None of them creates an order. An order exists only when the client presses Confirm on a price card (see agent.py).

Every check here runs in code, not in the prompt:
- identity: tools act for the session's client; no tool input can name another client's site
- pricing: prices come only from pricing.quote(), and the hours must fit the type of work
- frozen job: the site, the work and the price are fixed together under one quote id
- no smuggled amounts: a title, a description or a question can't carry a price the code didn't compute
- one decision per reply: either one question or one quote
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from . import pricing
from .decisions import Question
from .money import amounts, numbers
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

    def known_amounts(self) -> set[Decimal]:
        """The amounts the model may write: those of the quotes the client can act on, and the client's own numbers.

        A pressed option doesn't count as the client's words: the model wrote it.
        """
        known: set[Decimal] = set()
        for job in self.quotes.jobs.values():
            if job.status is not Status.CLOSED:
                known |= {job.quote.price, job.quote.reference_price, job.quote.savings}
        for text in self.user_messages:
            known |= numbers(text)
        return known

    def unknown_amounts(self, *texts: str) -> list[Decimal]:
        return sorted(set().union(*(amounts(t) for t in texts)) - self.known_amounts())


@dataclass(frozen=True)
class ToolOutcome:
    content: dict[str, object]
    is_error: bool


def _text(tool_input: dict[str, object], key: str, limit: int) -> str:
    value = str(tool_input.get(key) or "").strip()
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
        options = tuple(str(o).strip() for o in raw) if isinstance(raw, list) else ()
        if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS or len({o.casefold() for o in options}) != len(options):
            raise ToolError(f"options must be {MIN_OPTIONS} to {MAX_OPTIONS} different answers.")
        if any(not o or len(o) > MAX_OPTION for o in options):
            raise ToolError(f"Each option must have 1 to {MAX_OPTION} characters.")
        recommended = str(tool_input.get("recommended", "")).strip()
        if recommended not in options:
            raise ToolError("recommended must be one of the options, copied exactly.")
        self._refuse_unknown_amounts(session, text, reason, *options)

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
        self._refuse_unknown_amounts(session, title, description)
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
    def _refuse_unknown_amounts(session: Session, *texts: str) -> None:
        unknown = session.unknown_amounts(*texts)
        if unknown:
            listed = ", ".join(str(a) for a in unknown)
            raise ToolError(f"Remove these amounts, which come neither from a quote nor from the client: {listed}.")
