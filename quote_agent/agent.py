"""The agent loop: one client action in, one reply out, with every tool call checked and recorded.

The client acts in two ways. `reply` takes a typed message and may call the model. `choose` takes a button press; on a
price card it never calls the model, and it is the only path in the whole program that creates an order.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import anthropic

from .decisions import CHANGE, CONFIRM, Decision, Question, question_decision, quote_decision
from .gateway import ModelGateway, usage_tokens
from .language import detect_language, format_date, format_money, is_plain_yes, message
from .money import clean, visible
from .quotes import QuotedJob, Status
from .store import Store
from .tools import TOOLS, Session, ToolRunner

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (Path(__file__).parent / "prompt.md").read_text(encoding="utf-8").strip()

# Anything a model could take for the <app_event> tag, look-alike brackets and separators included.
_EVENT_TAG = re.compile(r"[<\u2039\u27e8\u3008\[({](?=[^<>]{0,12}?app[\W_]{0,12}event)", re.IGNORECASE)


@dataclass(frozen=True)
class Limits:
    max_input_chars: int = 1500
    max_user_messages: int = 15
    max_model_calls_per_reply: int = 6
    max_session_tokens: int = 150_000


@dataclass(frozen=True)
class ToolEvent:
    tool_use_id: str
    name: str
    input: dict[str, Any]
    output: dict[str, Any]
    is_error: bool


@dataclass(frozen=True)
class WithheldReply:
    """A reply the client never saw, because it stated numbers with no known origin."""

    text: str
    numbers: tuple[str, ...]


@dataclass
class Turn:
    user: str
    reply: str
    tool_events: list[ToolEvent] = field(default_factory=list)
    withheld: list[WithheldReply] = field(default_factory=list)
    decision: Decision | None = None  # the buttons to show under this reply
    stop: str = "end_turn"
    language: str = "en"  # the client's language, for what the code writes itself


class Agent:
    def __init__(
        self,
        gateway: ModelGateway,
        store: Store,
        client_id: int,
        today: date,
        limits: Limits | None = None,
    ) -> None:
        if client_id not in store.clients:
            raise ValueError(f"unknown client {client_id}")
        self.gateway = gateway
        self.store = store
        self.runner = ToolRunner(store)
        self.session = Session(client_id=client_id, today=today)
        self.limits = limits or Limits()
        self.chat_id = secrets.token_hex(8)  # quote ids start at Q1 in every chat: a UI needs this to tell them apart
        self.messages: list[dict[str, Any]] = []
        self.turns: list[Turn] = []
        self.tokens_used = 0
        # One action at a time per chat: a UI can fire two at once, and interleaved turns would corrupt the history.
        self._acting = threading.Lock()

    def reply(self, user_text: str) -> Turn:
        """Answer a typed message. Typed text never creates an order."""
        with self._acting:
            return self._reply(user_text)

    @property
    def open_decision(self) -> Decision | None:
        return self._open_decision(self._language())

    def choose(self, decision_id: str, option: int) -> Turn:
        """Act on a button. `decision_id` ties the click to what was on the screen, so a stale one does nothing."""
        with self._acting:
            job = self.session.quotes.get(decision_id)
            if job and option == CONFIRM:
                return self._confirm(job)
            if job and option == CHANGE and job.status is Status.SHOWN:
                self.session.quotes.close_open()
                return self._click(
                    option, job, "what_change", event=f"The client pressed Change something on quote {job.id}."
                )
            question = self.session.question
            if question and question.id == decision_id and 0 <= option < len(question.options):
                return self._reply(question.options[option], typed=False)
            return self._code_turn("", "stale", "stale")

    def _confirm(self, job: QuotedJob) -> Turn:
        """The only place where an order is created. The job and the price were frozen when the card was made."""
        event = None
        if job.status is Status.SHOWN:
            if job.site_id is not None and not self.store.is_active_site(self.session.client_id, job.site_id):
                self.session.quotes.close_open()  # deactivated since the card was made
                return self._code_turn("", "stale", "stale")
            request = self.store.add_request(
                client_id=self.session.client_id,
                site_id=job.site_id,
                title=job.title,
                description=job.description,
                hours=job.quote.hours,
                price=job.quote.price,
                quote_id=job.id,
            )
            job = self.session.quotes.mark_ordered(job, request.id)
            event = f"The client pressed Confirm on quote {job.id}. The app created request #{request.id}."
        elif job.status is not Status.ORDERED:  # a second click on an ordered card just repeats the answer
            return self._code_turn("", "stale", "stale")
        lang = self._language()
        return self._click(
            CONFIRM,
            job,
            "created",
            event=event,
            number=job.request_id,
            price=format_money(job.quote.price, lang),
            delivery=format_date(job.quote.delivery_date, lang),
        )

    def _click(self, option: int, job: QuotedJob, key: str, *, event: str | None, **values: object) -> Turn:
        lang = self._language()
        turn = self._code_turn(quote_decision(job, lang).options[option], key, "button", **values)
        if event:  # tell the model what happened, for its next reply
            self._record(_event(event), turn.reply)
        return turn

    def _reply(self, user_text: str, typed: bool = True) -> Turn:
        text = user_text.encode("utf-8", "replace").decode("utf-8").strip()  # no lone surrogates in the history
        if not text:
            return self._code_turn(text, "empty", "empty_input")
        if len(text) > self.limits.max_input_chars:
            return self._code_turn(text, "too_long", "input_too_long", limit=self.limits.max_input_chars)
        if self.session.client_turns >= self.limits.max_user_messages:
            return self._code_turn(text, "session_limit", "session_limit")
        if self.tokens_used >= self.limits.max_session_tokens:
            return self._code_turn(text, "token_limit", "token_limit")

        # The client can't pass typed text off as a message from the app.
        content = text
        if _EVENT_TAG.search(clean(text)):
            content = _EVENT_TAG.sub("&lt;", clean(text))
        if self.session.quotes.open and is_plain_yes(text):
            self.session.client_turns += 1
            turn = self._code_turn(text, "press_confirm", "press_confirm")
            self._record(content, turn.reply)
            return turn

        checkpoint = _Checkpoint(
            messages=len(self.messages),
            user_messages=len(self.session.user_messages),
            client_turns=self.session.client_turns,
            jobs=dict(self.session.quotes.jobs),
            question=self.session.question,
        )
        self.session.client_turns += 1
        if typed:
            self.session.user_messages.append(text)
        self.session.question = None  # answered, with a button or in the client's own words
        self.messages.append({"role": "user", "content": content})
        turn = Turn(user=text, reply="", language=self._language())
        self.turns.append(turn)

        try:
            failure = self._converse(turn)
        except anthropic.APIError:
            log.exception("model call failed")
            failure = "api_error"
        except Exception:  # whatever broke, a half-made exchange must not stay behind
            log.exception("reply failed")
            failure = "internal_error"
        return self._abort(turn, checkpoint, failure) if failure else turn

    def _converse(self, turn: Turn) -> str | None:
        """Call the model until it has a reply or a question. Returns why it failed, or None when the turn is done."""
        for _ in range(self.limits.max_model_calls_per_reply):
            response = self.gateway.create(system=SYSTEM_PROMPT, tools=TOOLS, messages=self.messages)
            self.tokens_used += usage_tokens(response.usage).total

            if response.stop_reason in ("refusal", "schema_enforcement_failed"):
                return response.stop_reason

            if not _can_be_sent_back(response.content):
                return "invalid_output"

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if tool_uses and response.stop_reason != "tool_use":
                # Cut off mid tool call (usually max_tokens): the input may be truncated, so never run it, and an
                # unanswered tool_use would make every later request invalid.
                return response.stop_reason or "incomplete_tool_call"

            if response.stop_reason == "tool_use":
                self._run_tools(turn, response.content, tool_uses)
                if self.session.question:  # the question is the reply: wait for the client
                    turn.reply = self.session.question.text
                    turn.decision = self._open_decision(turn.language)
                    return None
                continue

            if response.stop_reason == "pause_turn":
                if not response.content:
                    return "empty_pause"
                self.messages.append({"role": "assistant", "content": response.content})
                continue

            written = "".join(b.text for b in response.content if b.type == "text").strip()
            reply = visible(written)  # what is checked is what is delivered
            found = self.session.unexplained_in_reply(reply)
            if found:
                turn.withheld.append(WithheldReply(reply, tuple(found)))
                if len(turn.withheld) > 1:  # it already had its second chance
                    reply = message("quote_ready" if self.session.quotes.open else "no_price_yet", turn.language)
                    self.messages.append({"role": "assistant", "content": reply})
                    self._finish(turn, reply, "price_guard")
                    return None
                self.messages.append({"role": "assistant", "content": response.content})
                self.messages.append({"role": "user", "content": _event(_REWRITE.format(", ".join(found)))})
                continue

            reply = reply or message("quote_ready" if self.session.quotes.open else "fallback", turn.language)
            # Pass the content back unchanged, thinking blocks included, unless the client got something else.
            self.messages.append({"role": "assistant", "content": response.content if reply == written else reply})
            self._finish(turn, reply, response.stop_reason or "end_turn")
            return None

        return "too_many_steps"

    def _run_tools(self, turn: Turn, content: list[Any], tool_uses: list[Any]) -> None:
        self.messages.append({"role": "assistant", "content": content})
        results = []
        for block in tool_uses:
            tool_input = block.input if isinstance(block.input, dict) else {}
            outcome = self.runner.call(self.session, block.name, tool_input)
            turn.tool_events.append(ToolEvent(block.id, block.name, tool_input, outcome.content, outcome.is_error))
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(outcome.content, ensure_ascii=False),
                    "is_error": outcome.is_error,
                }
            )
        # All results of one assistant turn go back in a single user message.
        self.messages.append({"role": "user", "content": results})

    def _finish(self, turn: Turn, reply: str, stop: str) -> None:
        """Deliver a reply. A new quote becomes orderable here, and only here: its card goes out with the reply."""
        self.session.quotes.mark_shown()
        turn.reply, turn.stop = reply, stop
        turn.decision = self._open_decision(turn.language)

    def _abort(self, turn: Turn, checkpoint: _Checkpoint, reason: str) -> Turn:
        """End a reply that failed midway: drop the exchange, from the model's history and the session state alike.

        The client can simply try again. Nothing was ordered, because no step of a reply can create an order, and a
        card that was open before is open again.
        """
        del self.messages[checkpoint.messages :]
        del self.session.user_messages[checkpoint.user_messages :]
        self.session.client_turns = checkpoint.client_turns
        self.session.quotes.jobs = checkpoint.jobs
        self.session.question = checkpoint.question
        turn.reply, turn.stop = message("fallback", turn.language), reason
        turn.decision = self._open_decision(turn.language)
        return turn

    def _code_turn(self, user: str, key: str, stop: str, **values: object) -> Turn:
        """A reply written by the code, without the model."""
        lang = self._language(user)
        turn = Turn(user=user, reply=message(key, lang, **values), stop=stop, language=lang)
        turn.decision = self._open_decision(lang)
        self.turns.append(turn)
        return turn

    def _open_decision(self, lang: str) -> Decision | None:
        if self.session.question:
            return question_decision(self.session.question, lang)
        job = self.session.quotes.open
        return quote_decision(job, lang) if job else None

    def _record(self, user: str, assistant: str) -> None:
        self.messages.append({"role": "user", "content": user})
        self.messages.append({"role": "assistant", "content": assistant})

    def _language(self, *extra: str) -> str:
        return detect_language([*self.session.user_messages, *extra])


_REWRITE = (
    "Your last reply was not sent to the client: these numbers come neither from the open quote nor from the client: "
    "{}. Write it again without them. The app shows the price itself."
)


def _can_be_sent_back(content: list[Any]) -> bool:
    """False for a lone surrogate: it can't be encoded, so in the history it would make every later request fail."""
    parts = [b.input if b.type == "tool_use" else getattr(b, "text", "") for b in content]
    try:
        json.dumps(parts, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        return False
    return True


def _event(text: str) -> str:
    return f"<app_event>{text}</app_event>"


@dataclass(frozen=True)
class _Checkpoint:
    """What to restore when a reply is dropped."""

    messages: int
    user_messages: int
    client_turns: int
    jobs: dict[str, QuotedJob]
    question: Question | None
