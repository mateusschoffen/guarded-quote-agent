import pytest

import app
from quote_agent.gateway import text_turn, tool_turn
from quote_agent.tools import MAX_OPTIONS
from tests.helpers import ask, make_agent, quote

BOX, CHAT, AGENT, DECISION, CARD = range(5)
BUTTONS = slice(5, 5 + MAX_OPTIONS)
ORDERS = -1


def labels(view):
    return [b["value"] for b in view[BUTTONS] if b["visible"]]


@pytest.fixture
def scripted(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-used")

    def start(*turns):
        agent, _, _ = make_agent(turns)
        monkeypatch.setattr(app, "_new_agent", lambda: agent)

    return start


def test_question_card_and_order_through_the_buttons(scripted, monkeypatch):
    scripted(tool_turn(ask()), tool_turn(quote()), text_turn("Here is your quote."))
    view = app.respond("Change my banner", [], None)
    assert labels(view) == ["Main site", "Online ordering"]
    assert "Recommended: **Main site**. Most visitors land there." in view[CARD]["value"]

    view = app.press(0, "", *view[CHAT : DECISION + 1])
    assert labels(view) == ["Confirm", "Change something"] and "$84.00 CAD" in view[CARD]["value"]

    monkeypatch.delenv("ANTHROPIC_API_KEY")  # confirming needs no model
    view = app.press(0, "a draft", *view[CHAT : DECISION + 1])
    assert view[ORDERS] == [[1001, "Update homepage banner", "1h", "$84.00 CAD", "Q1"]]
    assert labels(view) == [] and not view[CARD]["visible"] and view[BOX] == "a draft"


def test_an_old_screen_cannot_order_a_new_card(scripted):
    scripted(tool_turn(quote(title="Old")), text_turn("Here."), tool_turn(quote(title="New")), text_turn("Here."))
    old = app.respond("Change my banner", [], None)
    new = app.respond("The footer instead", old[CHAT], old[AGENT])
    view = app.press(0, "", new[CHAT], new[AGENT], old[DECISION])
    assert view[ORDERS] == [] and labels(view) == ["Confirm", "Change something"]


def test_the_trace_shows_what_the_code_blocked(scripted):
    scripted(tool_turn(quote(site_id=20)), text_turn("Only $5!"), text_turn("Which site is it?"))
    trace = app.respond("Change rivieredental.ca", [], None)[-2]
    assert [row["blocked_by_code"] for row in trace] == [True, True]


def test_without_a_key_the_demo_says_so(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    view = app.respond("hi", [], None)
    assert "no API key" in view[CHAT][-1]["content"] and view[AGENT] is None


def test_new_chat_clears_everything():
    view = app.reset()
    assert view[CHAT] == [] and view[AGENT] is None and labels(view) == []
