"""How the agent reaches a model. The real gateway calls Claude; the scripted one replays canned turns for tests."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic
from anthropic.types.beta import BetaMessage, BetaTextBlock, BetaToolUseBlock, BetaUsage

DEFAULT_MODEL = "claude-opus-5-5"
# Thinking is always on for Claude Opus 5.5 and counts toward max_tokens, so leave room for it plus a tool call.
DEFAULT_MAX_TOKENS = 8192


@dataclass(frozen=True)
class Tokens:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    @property
    def total(self) -> int:
        return self.input + self.output + self.cache_read + self.cache_write

    def __add__(self, other: Tokens) -> Tokens:
        return Tokens(
            self.input + other.input,
            self.output + other.output,
            self.cache_read + other.cache_read,
            self.cache_write + other.cache_write,
        )


def usage_tokens(usage: Any) -> Tokens:
    """Tokens of every attempt behind one response.

    With server-side fallback, the top-level usage covers only the attempt that produced the message;
    `usage.iterations` lists every attempt, so it is the one to bill from when present.
    """
    entries = getattr(usage, "iterations", None) or [usage]
    total = Tokens()
    for e in entries:
        total += Tokens(
            getattr(e, "input_tokens", 0) or 0,
            getattr(e, "output_tokens", 0) or 0,
            getattr(e, "cache_read_input_tokens", 0) or 0,
            getattr(e, "cache_creation_input_tokens", 0) or 0,
        )
    return total


class ModelGateway(Protocol):
    model: str

    def create(self, *, system: str, tools: list[dict[str, object]], messages: list[dict[str, Any]]) -> BetaMessage: ...


class AnthropicGateway:
    """Claude through the Messages API. The agent loop stays in our code so every tool call can be checked."""

    def __init__(
        self, model: str | None = None, effort: str | None = None, max_tokens: int = DEFAULT_MAX_TOKENS
    ) -> None:
        self.client = anthropic.Anthropic(max_retries=2, timeout=60.0)
        self.model = model or os.environ.get("QUOTE_AGENT_MODEL", DEFAULT_MODEL)
        self.effort = effort or os.environ.get("QUOTE_AGENT_EFFORT", "medium")
        self.max_tokens = max_tokens

    def create(self, *, system: str, tools: list[dict[str, object]], messages: list[dict[str, Any]]) -> BetaMessage:
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            tools=tools,  # type: ignore[arg-type]
            messages=messages,  # type: ignore[arg-type]
            output_config={"effort": self.effort},  # type: ignore[typeddict-item]
            # The system prompt, tools and history are resent on every step of the tool loop: cache the prefix.
            cache_control={"type": "ephemeral"},
            # If the model declines for policy reasons, let the API retry on its default fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )


def text_turn(text: str, *, tokens: int = 50) -> BetaMessage:
    """A canned assistant turn that ends the reply."""
    return BetaMessage.model_construct(
        id="msg_scripted",
        type="message",
        role="assistant",
        model="scripted",
        content=[BetaTextBlock.model_construct(type="text", text=text, citations=None)],
        stop_reason="end_turn",
        stop_sequence=None,
        stop_details=None,
        usage=BetaUsage.model_construct(input_tokens=tokens, output_tokens=tokens),
    )


def tool_turn(*calls: tuple[str, str, dict[str, object]], text: str | None = None, tokens: int = 50) -> BetaMessage:
    """A canned assistant turn that calls tools. Each call is (tool_use_id, name, input)."""
    content: list[Any] = []
    if text:
        content.append(BetaTextBlock.model_construct(type="text", text=text, citations=None))
    for tool_use_id, name, tool_input in calls:
        content.append(BetaToolUseBlock.model_construct(type="tool_use", id=tool_use_id, name=name, input=tool_input))
    return BetaMessage.model_construct(
        id="msg_scripted",
        type="message",
        role="assistant",
        model="scripted",
        content=content,
        stop_reason="tool_use",
        stop_sequence=None,
        stop_details=None,
        usage=BetaUsage.model_construct(input_tokens=tokens, output_tokens=tokens),
    )


class ScriptedGateway:
    """Replays a fixed list of assistant turns and records every request, so tests never call the API."""

    model = "scripted"

    def __init__(self, turns: Sequence[BetaMessage]) -> None:
        self.turns = list(turns)
        self.requests: list[list[dict[str, Any]]] = []

    def create(self, *, system: str, tools: list[dict[str, object]], messages: list[dict[str, Any]]) -> BetaMessage:
        self.requests.append([dict(m) for m in messages])
        if not self.turns:
            raise AssertionError("ScriptedGateway ran out of turns")
        return self.turns.pop(0)
