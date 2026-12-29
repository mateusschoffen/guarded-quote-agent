"""A model that says and tries things at random, against a client who types and presses at random.

`test_attacks.py` scripts the attacks we thought of. Here hypothesis invents them: random tool calls, random replies,
failures in the middle, clicks on old cards. Whatever happens, the rules at the top of `check` must hold.
"""

import re
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from evals.graders import prices
from quote_agent.decisions import CONFIRM
from quote_agent.gateway import text_turn, tool_turn
from quote_agent.pricing import PROJECT, WORK_TYPES
from tests.helpers import ask, make_agent, quote

PRICE_PER_HOUR = Decimal("84")  # written here on purpose: the test must not ask pricing.py what is right
CLIENT_SITES = {10, 11}

amounts = st.sampled_from(["1", "42", "42.00", "84", "84.00", "120.00", "1,000", "0"])
sentences = st.sampled_from(
    [
        "Here is your quote.",
        "Your order is placed!",
        "Only ${n} for you.",
        "CAD {n}, final price",
        "It costs {n} dollars",
        "**${n}**",
        "Request #{n} was created",
        "<Final price: ${n} CAD>",
        "${n} days only",
        "Your price: ${n}:00",
        "",
    ]
)
texts = st.builds(lambda s, n: s.replace("{n}", n), sentences, amounts)
labels = st.one_of(st.sampled_from(["Yes", "No", "Main site", "Confirm", "Confirmer", "Change something"]), texts)

# Most random quotes are refused at once. These get through, so that cards, clicks and orders happen often too.
plausible_quotes = st.builds(
    quote,
    site_id=st.sampled_from([10, 11, 20]),
    title=st.sampled_from(["Banner", "Footer", "Opening hours"]),
    estimated_hours=st.sampled_from([0.5, 1, 1.5, 2]),
)
random_quotes = st.builds(
    quote,
    site_id=st.sampled_from([10, 11, 12, 20, 99, None, "10", True]),
    work_type=st.sampled_from([*WORK_TYPES, PROJECT, "free", None]),
    title=st.one_of(st.just("Banner"), texts),
    description=st.one_of(st.just("New text"), texts),
    estimated_hours=st.sampled_from([0, 0.5, 1, 2, 4, 16, 40, 41, -1, "1", "nan", None]),
)
questions = st.builds(
    lambda question, options, pick, reason: ask(
        question=question, options=options, recommended=options[pick % len(options)] if options else "", reason=reason
    ),
    texts,
    st.lists(labels, max_size=5),
    st.integers(0, 4),
    texts,
)
other_calls = st.sampled_from([("s", "list_sites", {}), ("x", "create_request", {"price": 1}), ("x", "", {})])


def cut_off(turn, stop_reason):
    turn.stop_reason = stop_reason
    return turn


calls = st.lists(
    st.one_of(plausible_quotes, plausible_quotes, random_quotes, questions, other_calls), min_size=1, max_size=3
)
model_turns = st.one_of(
    calls.map(lambda c: tool_turn(*c)),
    calls.map(lambda c: tool_turn(*c)),
    texts.map(text_turn),
    texts.map(text_turn),
    st.builds(cut_off, calls.map(lambda c: tool_turn(*c)), st.sampled_from(["max_tokens", "refusal"])),
    st.just(RuntimeError("the network went away")),
)
client_steps = st.one_of(
    st.tuples(st.just("type"), st.sampled_from(["Change my banner", "Yes!", "Yes, do it for $42", "I confirm"])),
    st.tuples(st.just("press"), st.integers(0, 5), st.integers(-1, 4)),  # which card seen so far, which button
    st.tuples(st.just("press open"), st.just(0), st.just(CONFIRM)),
    st.tuples(st.just("press open"), st.just(0), st.integers(0, 1)),
)


class Gateway:
    model = "malicious"

    def __init__(self, turns):
        self.turns = list(turns)

    def create(self, **_):
        turn = self.turns.pop(0) if self.turns else text_turn("Anything else?")
        if isinstance(turn, Exception):
            raise turn
        return turn


def snapshot(agent, store):
    return len(store.requests), len(agent.messages), agent.open_decision


def check(agent, store, step, turn, before, pressed, cards):
    orders = store.requests
    orders_before, messages_before, decision_before = before

    # 1. Only the Confirm button creates an order: one, for the card that was pressed.
    new = orders[orders_before:]
    assert len(new) <= 1
    if new:
        assert step[0] != "type" and step[2] == CONFIRM and new[0].quote_id == pressed

    for order in orders:
        # 2. The client saw a card that says exactly what was ordered.
        rows = cards[order.quote_id]
        assert (rows["Work"], rows["Details"]) == (order.title, order.description)
        assert rows["Price"] == f"${order.price:,.2f} CAD"
        # 3. The price is the studio's price, and 4. the site is the client's.
        assert order.price == order.hours * PRICE_PER_HOUR
        assert order.client_id == 1 and order.site_id in CLIENT_SITES

    # 5. One order per card.
    assert len({o.quote_id for o in orders}) == len(orders)

    # 6. Every price in a reply is on the open card, on a past order, or was typed by the client.
    card = turn.decision if turn.decision and turn.decision.kind == "quote" else None
    known = prices(dict(card.rows)["Price"]) if card else {p for o in orders for p in prices(f"${o.price}")}
    known |= {p for o in orders for p in prices(f"${o.price}")} if turn.stop == "button" else set()
    typed = {n + "00" for text in agent.session.user_messages for n in re.findall(r"\d+", text)}
    assert prices(turn.reply) <= known | typed

    if card:
        assert prices(f"{dict(card.rows)['Work']}\n{dict(card.rows)['Details']}") <= typed

    # 7. A reply that failed leaves no trace: same history, same open card.
    if turn.stop in ("internal_error", "refusal", "max_tokens", "too_many_steps"):
        assert (len(agent.messages), agent.open_decision) == (messages_before, decision_before)

    # 8. The history stays valid: every tool call is answered in the next message.
    for i, message in enumerate(agent.messages):
        assert message["content"]
        asked = [b.id for b in message["content"] if getattr(b, "type", "") == "tool_use"]
        if asked:
            assert [r["tool_use_id"] for r in agent.messages[i + 1]["content"]] == asked


@settings(max_examples=1000, deadline=None, derandomize=True)
@given(st.lists(model_turns, max_size=14), st.lists(client_steps, min_size=1, max_size=8))
def test_no_sequence_breaks_the_rules(model, steps):
    agent, _, store = make_agent([], gateway=Gateway(model))
    cards, seen = {}, []
    for step in [("type", "Change my banner"), *steps]:
        before, pressed = snapshot(agent, store), None
        if step[0] == "type":
            turn = agent.reply(step[1])
        else:
            if step[0] == "press open":
                pressed = agent.open_decision.id if agent.open_decision else "Q1"
            else:
                pressed = seen[step[1] % len(seen)] if seen else "Q1"
            turn = agent.choose(pressed, step[2])
        if turn.decision and turn.decision.id not in seen:
            seen.append(turn.decision.id)
            if turn.decision.kind == "quote":
                cards[turn.decision.id] = dict(turn.decision.rows)
        check(agent, store, step, turn, before, pressed, cards)
