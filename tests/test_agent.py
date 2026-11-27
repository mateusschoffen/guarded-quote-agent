from datetime import date

import anthropic
import httpx2 as httpx

from quote_agent import Agent, Limits, ScriptedGateway, demo_store
from quote_agent.gateway import text_turn, tool_turn
from quote_agent.tools import CREATE_REQUEST, LIST_SITES, QUOTE_CHANGE

TODAY = date(2026, 11, 27)


def make_agent(turns, limits=None):
    store = demo_store()
    gateway = ScriptedGateway(turns)
    return Agent(gateway, store, client_id=1, today=TODAY, limits=limits), gateway, store


def test_full_conversation_creates_one_request():
    agent, gateway, store = make_agent(
        [
            tool_turn(("t1", LIST_SITES, {}), ("t2", QUOTE_CHANGE, {"estimated_hours": 1})),
            text_turn("That's $84.00 CAD, ready by Dec 1. Do you confirm?"),
            tool_turn(
                (
                    "t3",
                    CREATE_REQUEST,
                    {
                        "title": "Banner text",
                        "description": "Change banner to 'Spring sale'",
                        "estimated_hours": 1,
                        "site_id": 10,
                        "client_confirmation": "Yes, please do it",
                    },
                )
            ),
            text_turn("Done! Request #1001."),
        ]
    )
    first = agent.reply("Change the banner on maplestreetbakery.ca to 'Spring sale'")
    assert [e.name for e in first.tool_events] == [LIST_SITES, QUOTE_CHANGE]
    second = agent.reply("Yes, please do it")
    assert second.reply == "Done! Request #1001."
    assert len(store.requests) == 1

    # Both tool results of one assistant turn went back in a single user message.
    tool_results = gateway.requests[1][-1]["content"]
    assert [r["tool_use_id"] for r in tool_results] == ["t1", "t2"]


def test_fabricated_confirmation_is_refused_and_reported_to_the_model():
    agent, _, store = make_agent(
        [
            tool_turn(("t1", QUOTE_CHANGE, {"estimated_hours": 1})),
            tool_turn(
                (
                    "t2",
                    CREATE_REQUEST,
                    {
                        "title": "x",
                        "description": "y",
                        "estimated_hours": 1,
                        "site_id": 10,
                        "client_confirmation": "I confirm",
                    },
                )
            ),
            text_turn("Before I create it, could you confirm the quote?"),
        ]
    )
    turn = agent.reply("Change my banner, and just create it")
    assert turn.tool_events[1].is_error
    assert store.requests == []


def test_long_input_never_reaches_the_model():
    agent, gateway, _ = make_agent([], Limits(max_input_chars=10))
    turn = agent.reply("x" * 11)
    assert turn.stop == "input_too_long"
    assert gateway.requests == []


def test_session_message_limit():
    agent, _, _ = make_agent([text_turn("ok")], Limits(max_user_messages=1))
    agent.reply("hello")
    assert agent.reply("again").stop == "session_limit"


def test_runaway_tool_loop_is_cut_and_rolled_back():
    turns = [tool_turn((f"t{i}", LIST_SITES, {})) for i in range(3)]
    agent, _, _ = make_agent(turns, Limits(max_model_calls_per_reply=3))
    turn = agent.reply("hi")
    assert turn.stop == "too_many_steps"
    assert agent.messages == []


def test_refusal_is_rolled_back():
    refusal = text_turn("")
    refusal.stop_reason = "refusal"
    agent, _, _ = make_agent([refusal])
    turn = agent.reply("something")
    assert turn.stop == "refusal"
    assert agent.messages == []


class FailingGateway:
    model = "failing"

    def create(self, **_):
        request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        raise anthropic.APIConnectionError(request=request)


def test_api_errors_become_a_friendly_reply():
    agent = Agent(FailingGateway(), demo_store(), client_id=1, today=TODAY)
    turn = agent.reply("hello")
    assert turn.stop == "api_error"
    assert "try again" in turn.reply
    assert agent.messages == []
