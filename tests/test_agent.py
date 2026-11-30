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


class FlakyGateway(ScriptedGateway):
    """Replays turns; an exception in the list is raised instead of returned."""

    def create(self, **kwargs):
        turn = super().create(**kwargs)
        if isinstance(turn, Exception):
            raise turn
        return turn


def connection_error():
    return anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


CREATE_INPUT = {
    "title": "Banner text",
    "description": "Change banner to 'Spring sale'",
    "estimated_hours": 1,
    "site_id": 10,
    "client_confirmation": "Yes, please do it",
}


def test_failure_after_a_created_request_keeps_it_and_tells_the_client():
    gateway = FlakyGateway(
        [
            tool_turn(("t1", QUOTE_CHANGE, {"estimated_hours": 1})),
            text_turn("That's $84.00 CAD. Do you confirm?"),
            tool_turn(("t2", CREATE_REQUEST, CREATE_INPUT)),
            connection_error(),  # the model call after the request was created fails
            tool_turn(("t3", CREATE_REQUEST, CREATE_INPUT)),  # the client retries and the model tries again
            text_turn("It's already created."),
        ]
    )
    store = demo_store()
    agent = Agent(gateway, store, client_id=1, today=TODAY)
    agent.reply("Change the banner to 'Spring sale'")

    failed = agent.reply("Yes, please do it")
    assert failed.stop == "api_error"
    assert "#1001" in failed.reply and "$84.00 CAD" in failed.reply and "December 1, 2026" in failed.reply
    assert agent.messages[-1] == {"role": "assistant", "content": failed.reply}

    retry = agent.reply("Yes, please do it")
    assert retry.tool_events[0].is_error  # the server refuses to spend the quote twice
    assert len(store.requests) == 1


def test_truncated_tool_call_is_never_run_and_rolled_back():
    cut = tool_turn(("t1", CREATE_REQUEST, {"title": "Ban"}))
    cut.stop_reason = "max_tokens"
    agent, _, store = make_agent([cut])
    turn = agent.reply("hi")
    assert turn.stop == "max_tokens"
    assert turn.tool_events == []
    assert agent.messages == []
    assert store.requests == []


def test_rollback_restores_the_session_state():
    agent, _, _ = make_agent(
        [tool_turn(("t1", QUOTE_CHANGE, {"estimated_hours": 1}))],
        Limits(max_model_calls_per_reply=1),
    )
    turn = agent.reply("Change the banner")
    assert turn.stop == "too_many_steps"
    # The model never showed this quote, so it must not count as quoted, and the message is not counted either.
    assert agent.session.quoted_at == {}
    assert agent.session.user_messages == []


def test_token_budget_counts_cache_and_every_fallback_attempt():
    from quote_agent.gateway import usage_tokens

    turn = text_turn("ok")
    turn.usage.cache_read_input_tokens = 1000
    turn.usage.cache_creation_input_tokens = 200
    assert usage_tokens(turn.usage).total == 50 + 50 + 1000 + 200

    class Attempt:
        def __init__(self, i, o):
            self.input_tokens, self.output_tokens = i, o

    turn.usage.iterations = [Attempt(300, 10), Attempt(400, 60)]  # a declined attempt, then the fallback
    assert usage_tokens(turn.usage).total == 770


def test_failure_after_a_created_request_answers_in_the_clients_language():
    fr_input = {**CREATE_INPUT, "client_confirmation": "Oui, allez-y"}
    gateway = FlakyGateway(
        [
            tool_turn(("t1", QUOTE_CHANGE, {"estimated_hours": 1})),
            text_turn("C'est 84,00 $ CAD. Confirmez-vous ?"),
            tool_turn(("t2", CREATE_REQUEST, fr_input)),
            connection_error(),
        ]
    )
    agent = Agent(gateway, demo_store(), client_id=1, today=TODAY)
    agent.reply("Bonjour, pouvez-vous changer la bannière pour « Soldes de printemps » ?")
    failed = agent.reply("Oui, allez-y")
    assert failed.stop == "api_error" and failed.language == "fr"
    assert "Votre demande nº 1001 a été créée : 84,00\u00a0$ CAD" in failed.reply
    assert "livraison estimée le 1er décembre 2026" in failed.reply
    assert "« Mes demandes »" in failed.reply


def test_api_error_reply_is_in_portuguese_for_a_portuguese_client():
    agent = Agent(FailingGateway(), demo_store(), client_id=1, today=TODAY)
    turn = agent.reply("Oi, quero mudar o texto da página inicial, por favor.")
    assert turn.stop == "api_error"
    assert turn.reply.startswith("Desculpe")
    assert agent.messages == []


def test_two_messages_at_once_on_the_same_chat_are_answered_one_after_the_other():
    # A web UI can fire two replies on one chat together (Enter and the Send button). Interleaved, the history
    # would hold two user turns in a row, which the API rejects for the rest of the chat.
    import threading
    import time
    from itertools import pairwise

    class SlowGateway(ScriptedGateway):
        def create(self, **kwargs):
            turn = super().create(**kwargs)
            time.sleep(0.2)
            return turn

    gateway = SlowGateway([text_turn("First answer."), text_turn("Second answer.")])
    agent = Agent(gateway, demo_store(), client_id=1, today=TODAY)
    start = threading.Barrier(2)

    def send(text):
        start.wait()
        agent.reply(text)

    threads = [threading.Thread(target=send, args=(t,)) for t in ("hello", "are you there?")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert [m["role"] for m in agent.messages] == ["user", "assistant", "user", "assistant"]
    for request in gateway.requests:
        roles = [m["role"] for m in request]
        assert roles[-1] == "user" and all(a != b for a, b in pairwise(roles))
