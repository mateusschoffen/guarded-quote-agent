import anthropic
import httpx2 as httpx
import pytest

from quote_agent import Agent, Limits, ScriptedGateway, demo_store
from quote_agent.decisions import CHANGE, CONFIRM
from quote_agent.gateway import text_turn, tool_turn
from quote_agent.language import message
from quote_agent.tools import LIST_SITES, QUOTE_CHANGE
from tests.helpers import TODAY, ask, make_agent, quote


def test_full_conversation_question_card_order():
    agent, gateway, store = make_agent(
        [
            tool_turn(("t1", LIST_SITES, {}), ask(i="t2")),
            tool_turn(quote(i="t3")),
            text_turn("Here is your quote."),
            text_turn("You're welcome!"),
        ]
    )
    first = agent.reply("Change the banner to 'Spring sale'")
    assert first.reply == "Which website is this for?"
    question = first.decision
    assert question.options == ("Main site", "Online ordering") and question.recommended == 0
    assert question.recommendation == "Most visitors land there."

    second = agent.choose(question.id, 0)
    assert second.user == "Main site" and [e.name for e in second.tool_events] == [QUOTE_CHANGE]
    card = second.decision
    assert card.kind == "quote" and card.options == ("Confirm", "Change something") and card.recommended is None
    for part in ("maplestreetbakery.ca", "$84.00 CAD", "$120.00 CAD", "December 1, 2026"):
        assert part in dict(card.rows).values()

    calls = len(gateway.requests)
    done = agent.choose(card.id, CONFIRM)
    assert "#1001" in done.reply and "$84.00 CAD" in done.reply and done.decision is None
    assert len(store.requests) == 1 and len(gateway.requests) == calls  # no model call to create an order

    agent.reply("Thanks!")
    assert "request #1001" in gateway.requests[-1][-3]["content"]  # the model knows about it now
    # Both tool results of one assistant turn went back in a single user message.
    assert [r["tool_use_id"] for r in gateway.requests[1][2]["content"]] == ["t1", "t2"]


def test_pressing_confirm_twice_creates_one_order():
    agent, _, store = make_agent([tool_turn(quote()), text_turn("Here.")])
    card = agent.reply("Change my banner").decision
    first, again = agent.choose(card.id, CONFIRM), agent.choose(card.id, CONFIRM)
    assert first.reply == again.reply and len(store.requests) == 1


def test_change_something_closes_the_card_without_calling_the_model():
    agent, gateway, store = make_agent([tool_turn(quote()), text_turn("Here.")])
    card = agent.reply("Change my banner").decision
    turn = agent.choose(card.id, CHANGE)
    assert turn.reply == message("what_change", "en") and turn.decision is None and len(gateway.requests) == 2
    assert agent.choose(card.id, CONFIRM).stop == "stale" and store.requests == []


def test_the_card_stays_open_while_the_client_asks_about_it():
    agent, _, store = make_agent([tool_turn(quote()), text_turn("Here."), text_turn("Yes, taxes are extra.")])
    card = agent.reply("Change my banner").decision
    assert agent.reply("Are taxes extra?").decision == card
    agent.choose(card.id, CONFIRM)
    assert len(store.requests) == 1


def test_a_question_can_be_answered_in_the_clients_own_words():
    agent, _, _ = make_agent([tool_turn(ask()), text_turn("Got it.")])
    question = agent.reply("Change my banner").decision
    assert agent.reply("Both of them").decision is None
    assert agent.choose(question.id, 0).stop == "stale"


@pytest.mark.parametrize(("decision_id", "option"), [("Q9", 0), ("A9", 0), ("A1", 7), ("A1", -1), ("", 0)])
def test_unknown_buttons_do_nothing(decision_id, option):
    agent, gateway, store = make_agent([tool_turn(ask())])
    agent.reply("Change my banner")
    turn = agent.choose(decision_id, option)
    assert turn.stop == "stale" and turn.decision.id == "A1"
    assert len(gateway.requests) == 1 and store.requests == []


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


def test_truncated_tool_call_is_never_run_and_rolled_back():
    cut = tool_turn(("t1", QUOTE_CHANGE, {"title": "Ban"}))
    cut.stop_reason = "max_tokens"
    agent, _, store = make_agent([cut])
    turn = agent.reply("hi")
    assert turn.stop == "max_tokens"
    assert turn.tool_events == []
    assert agent.messages == []
    assert store.requests == []


def test_output_that_never_matched_the_schema_is_dropped():
    broken = tool_turn(quote())
    broken.stop_reason = "schema_enforcement_failed"
    agent, _, _ = make_agent([broken])
    turn = agent.reply("hi")
    assert turn.stop == "schema_enforcement_failed" and turn.tool_events == [] and agent.messages == []


def test_a_failed_reply_leaves_the_open_card_as_it_was():
    gateway = FlakyGateway([tool_turn(quote()), text_turn("Here."), tool_turn(quote(title="New")), connection_error()])
    agent, _, store = make_agent([], gateway=gateway)
    card = agent.reply("Change my banner").decision
    history, state = list(agent.messages), list(agent.session.user_messages)

    failed = agent.reply("Actually, the footer")
    assert failed.stop == "api_error" and failed.decision == card
    assert agent.messages == history and agent.session.user_messages == state

    agent.choose(card.id, CONFIRM)
    assert [r.title for r in store.requests] == ["Update homepage banner"]


def test_a_failed_reply_to_a_question_leaves_the_question_open():
    agent, _, _ = make_agent([], gateway=FlakyGateway([tool_turn(ask()), connection_error(), text_turn("Got it.")]))
    question = agent.reply("Change my banner").decision
    assert agent.choose(question.id, 0).decision == question
    assert agent.choose(question.id, 0).reply == "Got it."


@pytest.mark.parametrize(
    ("ask_text", "price", "confirm", "created"),
    [
        ("Bonjour, pouvez-vous changer la bannière ?", "84,00\u00a0$ CAD", "Confirmer", "Votre demande nº 1001"),
        ("Oi, quero trocar o texto da página inicial.", "CA$ 84,00", "Confirmar", "Seu pedido nº 1001"),
    ],
)
def test_the_card_and_the_buttons_follow_the_clients_language(ask_text, price, confirm, created):
    agent, _, _ = make_agent([tool_turn(quote()), text_turn("Voilà.")])
    card = agent.reply(ask_text).decision
    assert price in dict(card.rows).values() and card.options[0] == confirm
    assert agent.choose(card.id, CONFIRM).reply.startswith(created)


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


def test_any_exception_rolls_back_and_the_chat_goes_on():
    agent, _, _ = make_agent([], gateway=FlakyGateway([tool_turn(quote()), RuntimeError("bug"), text_turn("Hello.")]))
    failed = agent.reply("Change my banner")
    assert failed.stop == "internal_error" and failed.decision is None and agent.messages == []
    assert agent.reply("hello").reply == "Hello."


def test_text_that_cannot_be_encoded_never_reaches_the_history():
    agent, gateway, _ = make_agent([text_turn("Hello.")])
    agent.reply("hi \ud83d there")
    gateway.requests[0][0]["content"].encode("utf-8")


def test_an_empty_model_reply_is_recorded_as_what_the_client_saw():
    empty = text_turn("")
    empty.content = []
    agent, _, _ = make_agent([tool_turn(quote()), empty])
    turn = agent.reply("Change my banner")
    assert turn.reply == message("quote_ready", "en")
    assert agent.messages[-1] == {"role": "assistant", "content": turn.reply}


@pytest.mark.parametrize("blank", ["", "  ", "\n"])
def test_a_blank_text_block_never_enters_the_history(blank):
    agent, _, _ = make_agent([text_turn(blank)])
    turn = agent.reply("Hello")
    assert agent.messages[-1] == {"role": "assistant", "content": turn.reply} and turn.reply


def test_an_empty_pause_ends_the_reply_cleanly():
    pause = text_turn("")
    pause.stop_reason, pause.content = "pause_turn", []
    agent, _, _ = make_agent([pause])
    assert agent.reply("Hello").stop == "empty_pause" and agent.messages == []


@pytest.mark.parametrize("broken", [text_turn("Hi \ud800"), tool_turn(ask(question="Which \ud800?"))])
def test_model_output_that_cannot_be_sent_back_is_dropped(broken):
    # A lone surrogate can't be encoded, so in the history it would make every later request fail.
    agent, _, _ = make_agent([broken])
    turn = agent.reply("Hello")
    assert turn.stop == "invalid_output" and agent.messages == [] and turn.decision is None
