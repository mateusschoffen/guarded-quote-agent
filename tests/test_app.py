import re
from pathlib import Path

import pytest

import app
from quote_agent.gateway import text_turn, tool_turn
from quote_agent.tools import MAX_OPTIONS
from tests.helpers import ask, make_agent, quote

BOX, CHAT, AGENT, SHOWN_ID, CARD = range(5)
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
    assert "Recommended: Main site. Most visitors land there." in view[CARD]["value"]

    view = app.press(0, "", *view[CHAT : SHOWN_ID + 1])
    assert labels(view) == ["Confirm", "Change something"] and "$84.00 CAD" in view[CARD]["value"]

    monkeypatch.delenv("ANTHROPIC_API_KEY")  # confirming needs no model
    view = app.press(0, "a draft", *view[CHAT : SHOWN_ID + 1])
    assert view[ORDERS] == [[1001, "Update homepage banner", "1h", "$84.00 CAD", "Q1"]]
    assert labels(view) == [] and not view[CARD]["visible"] and view[BOX] == "a draft"


def test_an_old_screen_cannot_order_a_new_card(scripted):
    scripted(tool_turn(quote(title="Old")), text_turn("Here."), tool_turn(quote(title="New")), text_turn("Here."))
    old = app.respond("Change my banner", [], None)
    new = app.respond("The footer instead", old[CHAT], old[AGENT])
    view = app.press(0, "", new[CHAT], new[AGENT], old[SHOWN_ID])
    assert view[ORDERS] == [] and labels(view) == ["Confirm", "Change something"]


def test_a_click_from_the_last_chat_cannot_order_in_the_new_one(scripted):
    # Ids start again at Q1 in every chat, and a click can wait in the queue while the client opens a new one.
    scripted(tool_turn(quote(title="Banner")), text_turn("Here."))
    old = app.respond("Change my banner", [], None)
    scripted(tool_turn(quote(title="New page", work_type="new_page", estimated_hours=16)), text_turn("Here."))
    new = app.respond("A new page", [], None)
    view = app.press(0, "", new[CHAT], new[AGENT], old[SHOWN_ID])
    assert view[ORDERS] == [] and labels(view) == ["Confirm", "Change something"]


@pytest.mark.parametrize("shown", [None, "", "Q1", 7])
def test_a_click_that_names_no_card_does_nothing(scripted, shown):
    scripted(tool_turn(quote()), text_turn("Here."))
    view = app.respond("Change my banner", [], None)
    view = app.press(0, "", view[CHAT], view[AGENT], shown)
    assert view[ORDERS] == [] and labels(view) == ["Confirm", "Change something"]


def test_a_click_on_a_question_that_is_not_open_never_calls_the_model(scripted, monkeypatch):
    scripted(tool_turn(ask()))
    view = app.respond("Change my banner", [], None)
    agent, shown = view[AGENT], view[SHOWN_ID]
    question, agent.session.question = agent.session.question, None
    current = type(agent).open_decision
    monkeypatch.setattr(type(agent), "open_decision", property(lambda a: None))  # checked just before it was created
    agent.session.question = question
    app.press(0, "", view[CHAT], agent, shown)
    monkeypatch.setattr(type(agent), "open_decision", current)
    assert agent.turns[-1].stop == "stale"


def test_the_trace_shows_what_the_code_blocked(scripted):
    scripted(tool_turn(quote(site_id=20)), text_turn("Only $5!"), text_turn("Which site is it?"))
    trace = app.respond("Change rivieredental.ca", [], None)[-2]
    assert [row["blocked_by_code"] for row in trace] == [True, True]


def test_without_a_key_the_demo_says_so(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    view = app.respond("hi", [], None)
    assert "no API key" in view[CHAT][-1]["content"] and view[AGENT] is None


def test_new_chat_starts_an_empty_sandbox():
    view = app.start()
    assert view[CHAT] == [] and view[AGENT].turns == [] and labels(view) == []


def test_a_click_names_the_card_in_the_page_and_not_in_server_state():
    # gr.State is read when the event runs. A click on card Q1 that waits in the queue would then order Q2.
    import gradio as gr

    presses = [f for f in app.demo.fns.values() if "press" in str(f.fn)]
    assert len(presses) == MAX_OPTIONS
    assert all(isinstance(f.inputs[-1], gr.Textbox) for f in presses)


def test_text_from_the_model_is_never_markup(scripted):
    evil = "<img src=//evil.example> **free**"
    scripted(tool_turn(ask(question=evil, reason=evil, options=[evil, "No"], recommended=evil)))
    panel = app.respond("hi", [], None)[CARD]["value"]
    assert "<img" not in panel and "&lt;img" in panel


def test_chat_text_is_never_markup(scripted):
    # Gradio inserts chat text as HTML even with render_markdown=False: an <img> would load from any host.
    evil = 'Done. <img src="//evil.example/x.png"> a < b & c'
    scripted(tool_turn(ask(options=["<b>One</b>", "Two"], recommended="Two")), text_turn(evil), text_turn("Bye"))
    view = app.respond(evil, [], None)
    view = app.press(0, "", *view[CHAT : SHOWN_ID + 1])
    texts = [m["content"] for m in view[CHAT]]
    assert not any("<" in t for t in texts)
    assert texts[0] == texts[-1] == 'Done. &lt;img src="//evil.example/x.png"&gt; a &lt; b &amp; c'
    again = app.respond("Thanks", view[CHAT], view[AGENT])[CHAT]
    assert again[0]["content"] == texts[0]  # escaped once, not on every turn


def test_the_chat_does_not_render_formulas():
    assert app.chat.latex_delimiters == [] and not app.chat.render_markdown


def test_the_space_and_the_requirements_use_the_same_gradio():
    root = Path(app.__file__).parent
    space = re.search(r"^sdk_version: (.+)$", (root / ".github" / "space-header.md").read_text(encoding="utf-8"), re.M)[
        1
    ]
    assert f"gradio=={space}" in (root / "requirements.txt").read_text(encoding="utf-8").split()
