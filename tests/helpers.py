from datetime import date

from quote_agent import Agent, ScriptedGateway, demo_store
from quote_agent.tools import ASK_CLIENT, QUOTE_CHANGE

TODAY = date(2026, 11, 27)

QUOTE_INPUT = {
    "site_id": 10,
    "work_type": "text_or_image",
    "title": "Update homepage banner",
    "description": "Change the banner text to 'Spring sale'.",
    "estimated_hours": 1,
}
QUESTION_INPUT = {
    "question": "Which website is this for?",
    "options": ["Main site", "Online ordering"],
    "recommended": "Main site",
    "reason": "Most visitors land there.",
}


def make_agent(turns, limits=None, gateway=None):
    store = demo_store()
    gateway = gateway or ScriptedGateway(turns)
    return Agent(gateway, store, client_id=1, today=TODAY, limits=limits), gateway, store


def quote(i="q", **overrides):
    return i, QUOTE_CHANGE, {**QUOTE_INPUT, **overrides}


def ask(i="a", **overrides):
    return i, ASK_CLIENT, {**QUESTION_INPUT, **overrides}
