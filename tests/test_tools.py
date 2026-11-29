from datetime import date
from decimal import Decimal

import pytest

from quote_agent.store import demo_store
from quote_agent.tools import CREATE_REQUEST, LIST_SITES, QUOTE_CHANGE, Session, ToolRunner

TODAY = date(2026, 11, 27)


@pytest.fixture
def store():
    return demo_store()


@pytest.fixture
def runner(store):
    return ToolRunner(store)


def make_session(client_id=1):
    return Session(client_id=client_id, today=TODAY)


def create_input(**overrides):
    data = {
        "title": "Update homepage banner",
        "description": "Change the banner text to 'Spring sale'.",
        "estimated_hours": 1,
        "site_id": 10,
        "client_confirmation": "yes, go ahead",
    }
    data.update(overrides)
    return data


def quoted_and_confirmed(runner, session, hours=1, confirmation="Yes, go ahead please"):
    session.user_messages.append("Please change my banner text")
    assert not runner.call(session, "q1", QUOTE_CHANGE, {"estimated_hours": hours}).is_error
    session.user_messages.append(confirmation)


def test_list_sites_shows_only_this_clients_active_sites(runner):
    out = runner.call(make_session(1), "t1", LIST_SITES, {})
    domains = [s["domain"] for s in out.content["sites"]]
    assert domains == ["maplestreetbakery.ca", "order.maplestreetbakery.ca"]  # no inactive, no other client


def test_happy_path_creates_request_priced_by_code(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session)
    out = runner.call(session, "c1", CREATE_REQUEST, create_input())
    assert not out.is_error
    assert out.content["price"] == "$84.00 CAD"
    assert store.requests[0].price == Decimal("84.00")


def test_model_cannot_set_a_price(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session)
    runner.call(session, "c1", CREATE_REQUEST, create_input(price="$1.00"))
    assert store.requests[0].price == Decimal("84.00")


def test_create_requires_a_quote_for_those_hours(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session, hours=1)
    out = runner.call(session, "c1", CREATE_REQUEST, create_input(estimated_hours=3))
    assert out.is_error and "not quoted" in out.content["error"]
    assert store.requests == []


def test_confirmation_must_be_the_clients_own_words(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session, confirmation="hmm, let me think")
    out = runner.call(session, "c1", CREATE_REQUEST, create_input(client_confirmation="Yes, I confirm"))
    assert out.is_error
    assert store.requests == []


def test_short_fragment_cannot_be_lifted_from_a_refusal(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session, confirmation="I'm not ok with that price")
    out = runner.call(session, "c1", CREATE_REQUEST, create_input(client_confirmation="ok"))
    assert out.is_error
    assert store.requests == []


def test_a_one_word_reply_is_a_valid_confirmation(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session, confirmation="Yes!")
    out = runner.call(session, "c1", CREATE_REQUEST, create_input(client_confirmation="yes!"))
    assert not out.is_error


def test_confirmation_written_before_the_quote_does_not_count(runner, store):
    session = make_session()
    session.user_messages.append("yes, go ahead with whatever it costs")
    runner.call(session, "q1", QUOTE_CHANGE, {"estimated_hours": 1})
    out = runner.call(session, "c1", CREATE_REQUEST, create_input())
    assert out.is_error
    assert store.requests == []


def test_site_of_another_client_is_rejected(runner, store):
    session = make_session(1)
    quoted_and_confirmed(runner, session)
    out = runner.call(session, "c1", CREATE_REQUEST, create_input(site_id=20))  # client 2's site
    assert out.is_error
    assert store.requests == []


def test_inactive_site_is_rejected(runner):
    session = make_session(1)
    quoted_and_confirmed(runner, session)
    assert runner.call(session, "c1", CREATE_REQUEST, create_input(site_id=12)).is_error


def test_replayed_tool_call_runs_once(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session)
    first = runner.call(session, "c1", CREATE_REQUEST, create_input())
    again = runner.call(session, "c1", CREATE_REQUEST, create_input())
    assert first == again
    assert len(store.requests) == 1


def test_one_confirmation_creates_at_most_one_request(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session)
    runner.call(session, "c1", CREATE_REQUEST, create_input())
    out = runner.call(session, "c2", CREATE_REQUEST, create_input())  # new id, same confirmation
    assert out.is_error and "already used" in out.content["error"]
    assert len(store.requests) == 1


def test_another_clients_session_cannot_replay_a_tool_call(runner):
    session = make_session(1)
    quoted_and_confirmed(runner, session)
    runner.call(session, "c1", CREATE_REQUEST, create_input())
    out = runner.call(make_session(2), "c1", CREATE_REQUEST, create_input())
    assert out.is_error and "request_number" not in out.content


def test_unknown_tool_is_an_error(runner):
    assert runner.call(make_session(), "x1", "delete_everything", {}).is_error


def test_a_repeated_yes_cannot_spend_the_same_quote_twice(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session)
    assert not runner.call(session, "c1", CREATE_REQUEST, create_input()).is_error
    session.user_messages.append("yes, go ahead")  # the client retries, e.g. after an error
    out = runner.call(session, "c2", CREATE_REQUEST, create_input())
    assert out.is_error and "quote was already used" in out.content["error"]
    assert len(store.requests) == 1


def test_a_new_quote_and_confirmation_allow_another_request(runner, store):
    session = make_session()
    quoted_and_confirmed(runner, session)
    runner.call(session, "c1", CREATE_REQUEST, create_input())
    session.user_messages.append("Now please also change the footer")
    runner.call(session, "q2", QUOTE_CHANGE, {"estimated_hours": 1})
    session.user_messages.append("yes, go ahead")
    assert not runner.call(session, "c2", CREATE_REQUEST, create_input()).is_error
    assert len(store.requests) == 2
