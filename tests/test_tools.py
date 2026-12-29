import pytest

from quote_agent.quotes import Status
from quote_agent.store import demo_store
from quote_agent.tools import ASK_CLIENT, LIST_SITES, QUOTE_CHANGE, Session, ToolRunner
from tests.helpers import QUESTION_INPUT, QUOTE_INPUT, TODAY


@pytest.fixture
def runner():
    return ToolRunner(demo_store())


@pytest.fixture
def session():
    return Session(client_id=1, today=TODAY)


def test_list_sites_shows_only_this_clients_active_sites(runner, session):
    domains = [s["domain"] for s in runner.call(session, LIST_SITES, {}).content["sites"]]
    assert domains == ["maplestreetbakery.ca", "order.maplestreetbakery.ca"]  # no inactive, no other client


def test_a_quote_is_priced_by_code_and_ignores_a_price_from_the_model(runner, session):
    out = runner.call(session, QUOTE_CHANGE, {**QUOTE_INPUT, "price": "$1.00"})
    assert out.content["quote_id"] == "Q1" and out.content["price"] == "$84.00 CAD"


@pytest.mark.parametrize("site_id", [20, 12, 999, None, "10", True])  # 20: another client's site, 12: inactive
def test_only_an_active_site_of_this_client_can_be_quoted(runner, session, site_id):
    assert runner.call(session, QUOTE_CHANGE, {**QUOTE_INPUT, "site_id": site_id}).is_error
    assert session.quotes.open is None


def test_a_client_without_sites_can_be_quoted_without_one(session):
    store = demo_store()
    store.sites = []
    assert not ToolRunner(store).call(session, QUOTE_CHANGE, {**QUOTE_INPUT, "site_id": None}).is_error


@pytest.mark.parametrize("bad", [{"title": ""}, {"title": "x" * 121}, {"description": " "}, {"estimated_hours": "?"}])
def test_incomplete_quotes_are_refused(runner, session, bad):
    assert runner.call(session, QUOTE_CHANGE, {**QUOTE_INPUT, **bad}).is_error


def test_a_new_quote_closes_the_open_one_and_says_so(runner, session):
    runner.call(session, QUOTE_CHANGE, QUOTE_INPUT)
    out = runner.call(session, QUOTE_CHANGE, QUOTE_INPUT)
    assert out.content["quote_id"] == "Q2" and "Q1 is closed" in out.content["replaced"]
    assert [j.status for j in session.quotes.jobs.values()] == [Status.CLOSED, Status.QUOTED]


def test_amounts_the_client_wrote_can_be_part_of_the_work(runner, session):
    work = {**QUOTE_INPUT, "description": "Change the croissant price to $4.50."}
    assert runner.call(session, QUOTE_CHANGE, work).is_error
    session.user_messages.append("Change the croissant price to 4.50")
    assert not runner.call(session, QUOTE_CHANGE, work).is_error


@pytest.mark.parametrize(
    "bad",
    [
        {"question": ""},
        {"reason": ""},
        {"options": ["Only one"], "recommended": "Only one"},
        {"options": ["a", "b", "c", "d", "e"], "recommended": "a"},
        {"options": ["Same", "same"], "recommended": "Same"},
        {"options": "Main site", "recommended": "Main site"},
        {"options": ["a", "x" * 81], "recommended": "a"},
        {"recommended": "Something else"},
    ],
)
def test_malformed_questions_are_refused(runner, session, bad):
    assert runner.call(session, ASK_CLIENT, {**QUESTION_INPUT, **bad}).is_error
    assert session.question is None


def test_unknown_tool_is_an_error(runner, session):
    assert runner.call(session, "delete_everything", {}).is_error
