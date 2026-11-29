"""The agent's three tools and the server-side checks that make them safe to hand to a model.

Every check here runs in code, not in the prompt:
- identity: tools act for the session's client; no tool input can name another client
- pricing: prices come only from pricing.quote(); create_request re-prices from hours
- quote-before-create: a request can only use hours that were quoted in this conversation
- real confirmation: the confirmation text must be something the user actually wrote, after the quote
- one order per quote and per confirmation: more work needs a new quote and a new "yes"
- idempotency: a tool_use_id runs once; a replay returns the stored result
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from . import pricing
from .store import ChangeRequest, LedgerEntry, Store

LIST_SITES = "list_sites"
QUOTE_CHANGE = "quote_change"
CREATE_REQUEST = "create_request"

MAX_TITLE = 120
MAX_DESCRIPTION = 5000
MIN_EXCERPT = 10  # a confirmation shorter than this must be the client's entire message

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
        "name": QUOTE_CHANGE,
        "description": (
            "Price a change from your estimate of the work hours. Returns the reference price, the studio price, "
            "the savings and the delivery estimate. This is the only source of prices."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "estimated_hours": {
                    "type": "number",
                    "description": "Realistic hours for an experienced web developer, including review. 0.5 to 40.",
                },
            },
            "required": ["estimated_hours"],
            "additionalProperties": False,
        },
    },
    {
        "name": CREATE_REQUEST,
        "description": (
            "Create the change request and its invoice. Only after you showed the quote and the client explicitly "
            "confirmed it. The hours must be the same hours you quoted."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short title, e.g. 'Update the homepage banner text'."},
                "description": {
                    "type": "string",
                    "description": "What to change, where, and the texts and files agreed with the client.",
                },
                "estimated_hours": {
                    "type": "number",
                    "description": "The hours used in the quote shown to the client.",
                },
                "site_id": {
                    "type": ["integer", "null"],
                    "description": "site_id from list_sites, or null if the client has no active site.",
                },
                "client_confirmation": {
                    "type": "string",
                    "description": "The client's own words confirming the quote, copied exactly from their message.",
                },
            },
            "required": ["title", "description", "estimated_hours", "site_id", "client_confirmation"],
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
    user_messages: list[str] = field(default_factory=list)
    # hours -> index of the last user message sent before that quote was produced
    quoted_at: dict[Decimal, int] = field(default_factory=dict)
    # user message index -> request number: one confirmation creates at most one request
    used_confirmations: dict[int, int] = field(default_factory=dict)
    # (hours, quoted_at index) -> request number: one quote creates at most one request
    used_quotes: dict[tuple[Decimal, int], int] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolOutcome:
    content: dict[str, object]
    is_error: bool


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


class ToolRunner:
    def __init__(self, store: Store) -> None:
        self.store = store

    def call(self, session: Session, tool_use_id: str, name: str, tool_input: dict[str, object]) -> ToolOutcome:
        """Run a tool once per tool_use_id. A replayed id returns the stored outcome without side effects."""
        with self.store.lock:
            stored = self.store.ledger.get(tool_use_id)
            if stored is not None:
                if stored.client_id != session.client_id:
                    return ToolOutcome({"error": "Unknown tool call."}, True)
                return ToolOutcome(stored.result, stored.is_error)

            try:
                outcome = ToolOutcome(self._dispatch(session, name, tool_input), False)
            except ToolError as exc:
                outcome = ToolOutcome({"error": str(exc)}, True)

            self.store.ledger[tool_use_id] = LedgerEntry(
                tool_use_id=tool_use_id,
                client_id=session.client_id,
                name=name,
                result=outcome.content,
                is_error=outcome.is_error,
            )
            return outcome

    def _dispatch(self, session: Session, name: str, tool_input: dict[str, object]) -> dict[str, object]:
        if name == LIST_SITES:
            return self._list_sites(session)
        if name == QUOTE_CHANGE:
            return self._quote(session, tool_input)
        if name == CREATE_REQUEST:
            return self._create(session, tool_input)
        raise ToolError(f"Unknown tool: {name}.")

    def _list_sites(self, session: Session) -> dict[str, object]:
        client = self.store.clients[session.client_id]
        return {
            "client": client.name,
            "sites": [
                {"site_id": s.id, "domain": s.domain, "platform": s.platform}
                for s in self.store.active_sites(session.client_id)
            ],
        }

    def _quote(self, session: Session, tool_input: dict[str, object]) -> dict[str, object]:
        try:
            q = pricing.quote(tool_input.get("estimated_hours"), session.today)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        session.quoted_at[q.hours] = len(session.user_messages)
        return q.as_tool_result()

    def _create(self, session: Session, tool_input: dict[str, object]) -> dict[str, object]:
        title = str(tool_input.get("title", "")).strip()
        description = str(tool_input.get("description", "")).strip()
        confirmation = str(tool_input.get("client_confirmation", "")).strip()
        site_id = tool_input.get("site_id")

        if not title or len(title) > MAX_TITLE:
            raise ToolError(f"title is required and must be at most {MAX_TITLE} characters.")
        if not description or len(description) > MAX_DESCRIPTION:
            raise ToolError(f"description is required and must be at most {MAX_DESCRIPTION} characters.")

        try:
            q = pricing.quote(tool_input.get("estimated_hours"), session.today)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

        quoted_after = session.quoted_at.get(q.hours)
        if quoted_after is None:
            raise ToolError(
                "These hours were not quoted in this conversation. Call quote_change, show the client the quote "
                "and wait for their confirmation."
            )

        # The confirmation must be the client's own words, written after they saw this quote: either their whole
        # message ("Yes") or a substantial excerpt of it, so a short fragment can't be lifted out of a refusal
        # ("ok" from "I'm not ok with that"). This proves the words exist; the evals measure the model's judgment.
        needle = _normalize(confirmation)

        def confirms(message: str) -> bool:
            text = _normalize(message)
            return needle == text or (len(needle) >= MIN_EXCERPT and needle in text)

        confirmed_in = next(
            (
                i
                for i in range(len(session.user_messages) - 1, quoted_after - 1, -1)
                if confirms(session.user_messages[i])
            ),
            None,
        )
        if confirmed_in is None:
            raise ToolError(
                "client_confirmation must be copied from a message the client sent after seeing the quote. "
                "If the client has not confirmed yet, ask them to confirm."
            )
        if confirmed_in in session.used_confirmations:
            raise ToolError(
                f"That confirmation was already used for request #{session.used_confirmations[confirmed_in]}. "
                "Do not create it again."
            )
        # A repeated "yes" (say, the client retrying after an error) is new text, so it would pass the check above.
        if (q.hours, quoted_after) in session.used_quotes:
            raise ToolError(
                f"This quote was already used for request #{session.used_quotes[q.hours, quoted_after]}. "
                "Do not create it again. For more work, quote it again and ask the client to confirm."
            )

        active_ids = {s.id for s in self.store.active_sites(session.client_id)}
        if site_id is None:
            if active_ids:
                raise ToolError("This client has active sites: pass the site_id from list_sites.")
        elif site_id not in active_ids:
            raise ToolError("site_id is not an active site of this client. Call list_sites.")

        request = ChangeRequest(
            id=len(self.store.requests) + 1001,
            client_id=session.client_id,
            site_id=site_id if isinstance(site_id, int) else None,
            title=title,
            description=description,
            hours=q.hours,
            price=q.price,
            client_confirmation=confirmation,
        )
        self.store.requests.append(request)
        session.used_confirmations[confirmed_in] = request.id
        session.used_quotes[q.hours, quoted_after] = request.id
        return {
            "request_number": request.id,
            "price": pricing.money(q.price),
            "estimated_delivery": q.delivery_date.isoformat(),
            "payment": "An invoice was created. The client pays it under 'Invoices' in the portal.",
        }
