"""The agent loop: one client message in, one reply out, with every tool call checked and recorded."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import anthropic

from .gateway import ModelGateway, usage_tokens
from .language import detect_language, format_date, format_money, message
from .store import Store
from .tools import CREATE_REQUEST, TOOLS, Session, ToolRunner

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (Path(__file__).parent / "prompt.md").read_text(encoding="utf-8").strip()

FALLBACK_REPLY = message("fallback", "en")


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


@dataclass
class Turn:
    user: str
    reply: str
    tool_events: list[ToolEvent] = field(default_factory=list)
    stop: str = "end_turn"
    language: str = "en"  # the client's language, for the replies the code writes itself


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
        self.messages: list[dict[str, Any]] = []
        self.turns: list[Turn] = []
        self.tokens_used = 0
        # One reply at a time per chat: a UI can fire two at once, and interleaved turns would corrupt the history.
        self._replying = threading.Lock()

    def reply(self, user_text: str) -> Turn:
        with self._replying:
            return self._reply(user_text)

    def _reply(self, user_text: str) -> Turn:
        text = user_text.strip()
        lang = detect_language([*self.session.user_messages, text])
        turn = Turn(user=text, reply="", language=lang)
        self.turns.append(turn)

        if not text:
            turn.reply, turn.stop = message("empty", lang), "empty_input"
            return turn
        if len(text) > self.limits.max_input_chars:
            turn.reply, turn.stop = message("too_long", lang, limit=self.limits.max_input_chars), "input_too_long"
            return turn
        if len(self.session.user_messages) >= self.limits.max_user_messages:
            turn.reply, turn.stop = message("session_limit", lang), "session_limit"
            return turn
        if self.tokens_used >= self.limits.max_session_tokens:
            turn.reply, turn.stop = message("token_limit", lang), "token_limit"
            return turn

        checkpoint = _Checkpoint(
            messages=len(self.messages),
            user_messages=len(self.session.user_messages),
            quoted_at=dict(self.session.quoted_at),
        )
        self.session.user_messages.append(text)
        self.messages.append({"role": "user", "content": text})

        for _ in range(self.limits.max_model_calls_per_reply):
            try:
                response = self.gateway.create(system=SYSTEM_PROMPT, tools=TOOLS, messages=self.messages)
            except anthropic.APIError:
                log.exception("model call failed")
                return self._abort(turn, checkpoint, "api_error")

            self.tokens_used += usage_tokens(response.usage).total

            if response.stop_reason == "refusal":
                return self._abort(turn, checkpoint, "refusal")

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if tool_uses and response.stop_reason != "tool_use":
                # Cut off mid tool call (usually max_tokens): the input may be truncated, so never run it, and an
                # unanswered tool_use would make every later request invalid.
                return self._abort(turn, checkpoint, response.stop_reason or "incomplete_tool_call")

            # Pass the content back unchanged, thinking blocks included.
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "pause_turn":
                continue

            if response.stop_reason == "tool_use":
                results = []
                for block in tool_uses:
                    tool_input = block.input if isinstance(block.input, dict) else {}
                    outcome = self.runner.call(self.session, block.id, block.name, tool_input)
                    turn.tool_events.append(
                        ToolEvent(block.id, block.name, tool_input, outcome.content, outcome.is_error)
                    )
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
                continue

            reply = "".join(b.text for b in response.content if b.type == "text").strip()
            turn.reply = reply or message("fallback", turn.language)
            turn.stop = response.stop_reason or "end_turn"
            return turn

        return self._abort(turn, checkpoint, "too_many_steps")

    def _abort(self, turn: Turn, checkpoint: _Checkpoint, reason: str) -> Turn:
        """End a reply that failed midway.

        Normally the exchange is dropped, from the model's history and the session state alike, so the client can
        simply try again. But a created request can't be undone: dropping that exchange would let a retried "yes"
        create a second one. Then the exchange is kept and closed with a reply built from the tool result.
        """
        turn.stop = reason
        created = [e for e in turn.tool_events if e.name == CREATE_REQUEST and not e.is_error]
        if created:
            out = created[-1].output
            request = next(r for r in self.store.requests if r.id == out["request_number"])
            turn.reply = message(
                "created",
                turn.language,
                number=request.id,
                price=format_money(request.price, turn.language),
                delivery=format_date(date.fromisoformat(out["estimated_delivery"]), turn.language),
            )
            # Close the exchange so the history still alternates and ends with the assistant.
            if self.messages[-1]["role"] == "user":
                self.messages.append({"role": "assistant", "content": turn.reply})
            return turn

        del self.messages[checkpoint.messages :]
        del self.session.user_messages[checkpoint.user_messages :]
        self.session.quoted_at = checkpoint.quoted_at
        turn.reply = message("fallback", turn.language)
        return turn


@dataclass(frozen=True)
class _Checkpoint:
    """What to restore when a reply is dropped."""

    messages: int
    user_messages: int
    quoted_at: dict[Decimal, int]
