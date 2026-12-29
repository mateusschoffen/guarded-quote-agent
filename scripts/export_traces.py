"""Run the stories through the real code and write what happened, for the visual page and the README gallery.

    python -m scripts.export_traces           # write docs/traces.json, the README gallery and its animation
    python -m scripts.export_traces --check   # fail if any is out of date (tests/test_docs.py runs this check)

No API key and no cost: the model's lines are scripted. Every price, card, refusal and order comes from quote_agent.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from quote_agent import Agent, ScriptedGateway, demo_store
from quote_agent.agent import Turn
from quote_agent.decisions import CHANGE, CONFIRM, Decision
from quote_agent.language import format_money
from quote_agent.tools import ASK_CLIENT
from scripts.hero import THEMES, hero
from scripts.stories import STORIES, Press, Story, Type, model_turn

ROOT = Path(__file__).parent.parent
TRACES = ROOT / "docs" / "traces.json"
README = ROOT / "README.md"
PAGE = "https://mateusschoffen.github.io/guarded-quote-agent/"
START, END = "<!-- gallery: written by scripts/export_traces.py -->", "<!-- /gallery -->"
TODAY = date(2026, 11, 27)  # fixed, so the dates on the cards don't change
LANGUAGES = ("en", "pt")


def _card(decision: Decision | None) -> dict[str, Any] | None:
    if decision is None:
        return None
    return {
        "id": decision.id,
        "kind": decision.kind,
        "heading": decision.heading,
        "rows": [list(row) for row in decision.rows],
        "options": list(decision.options),
        "recommended": decision.recommended,
        "advice": decision.recommendation,
    }


class _Recorder:
    """Plays one story in one language and writes down each step."""

    def __init__(self, story: Story, lang: str) -> None:
        self.lang = lang
        self.store = demo_store()
        turns = [step for action in story.actions for step in action.model]
        self.gateway = ScriptedGateway([model_turn(step, lang, i) for i, step in enumerate(turns, 1)])
        self.agent = Agent(self.gateway, self.store, client_id=1, today=TODAY)
        self.notes = iter(story.notes)
        self.steps: list[dict[str, Any]] = []
        self.card: Decision | None = None
        self.seen: list[Decision] = []

    def _step(self, **step: Any) -> None:
        orders = [
            {"id": r.id, "title": r.title, "price": format_money(r.price, self.lang)} for r in self.store.requests
        ]
        self.steps.append({**step, "card": _card(self.card), "orders": orders})

    def play(self, action: Type | Press) -> None:
        orders = len(self.store.requests)
        before = self.card
        if isinstance(action, Type):
            turn = self.agent.reply(action.text[self.lang])
            client = {"does": "type", "text": action.text[self.lang]}
        else:
            decision, option = self._target(action.button)
            turn = self.agent.choose(decision.id, option)
            client = {"does": "press", "text": decision.options[option], "old": action.button == "old confirm"}
        self.card = turn.decision
        if not action.model:  # answered by the code alone
            ordered = len(self.store.requests) > orders
            self._step(who="client", **client, code={"stop": turn.stop, "ordered": ordered}, reply=turn.reply)
        else:
            self._model_steps(turn, client, before)
        if turn.decision and turn.decision not in self.seen:
            self.seen.append(turn.decision)

    def _target(self, button: str) -> tuple[Decision, int]:
        if button == "old confirm":
            return next(d for d in self.seen if d.kind == "quote"), CONFIRM
        assert self.card is not None
        option = {"confirm": CONFIRM, "change": CHANGE, "recommended": self.card.recommended}[button]
        assert option is not None
        return self.card, option

    def _model_steps(self, turn: Turn, client: dict[str, Any], before: Decision | None) -> None:
        after = self.card
        self.card = before if client["does"] == "type" else None
        self._step(who="client", **client)
        for event in turn.tool_events:
            asked = event.name == ASK_CLIENT and not event.is_error
            self.card = after if asked else self.card
            self._step(
                who="model",
                does="call",
                tool=event.name,
                input=event.input,
                result=event.output,
                allowed=not event.is_error,
                note=next(self.notes)[self.lang],
                **({"reply": turn.reply} if asked else {}),
            )
            if asked:
                return
        for held in turn.withheld:
            self._step(
                who="model",
                does="say",
                text=held.text,
                allowed=False,
                numbers=list(held.numbers),
                note=next(self.notes)[self.lang],
            )
        self.card = after
        self._step(
            who="model", does="say", text=turn.reply, allowed=True, note=next(self.notes)[self.lang], reply=turn.reply
        )


def play(story: Story, lang: str) -> dict[str, Any]:
    recorder = _Recorder(story, lang)
    for action in story.actions:
        recorder.play(action)
    if recorder.gateway.turns or next(recorder.notes, None) is not None:
        raise ValueError(f"{story.id}: the code did not go through every line and note of the script")
    return {
        "id": story.id,
        "title": story.title[lang],
        "lead": story.lead[lang],
        "ending": story.ending[lang],
        "steps": recorder.steps,
    }


def traces() -> str:
    data = {lang: [play(story, lang) for story in STORIES] for lang in LANGUAGES}
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def _tried(step: dict[str, Any]) -> str:
    if step["does"] == "say":
        return f"“{step['text']}”"
    values = step["input"]
    if "estimated_hours" in values:
        hours = "half an hour" if values["estimated_hours"] == 0.5 else f"{values['estimated_hours']} hour"
        work = values["work_type"].replace("_", " ")
        return f"Asked for a price: {work}, {hours}, on website {values['site_id']}"
    return f"Tried to create the order by itself, with a price of {values['price']}"


def _answered(step: dict[str, Any]) -> str:
    if step["does"] == "say":
        return f"Reply held back: nobody gave the number {', '.join(step['numbers'])}"
    return str(step["result"]["error"])


def gallery() -> str:
    """The attacks as a table, one row per story, with the exact words of the code."""
    lines = [
        "| What happened | What the model tried | What the code answered | Orders |",
        "|---|---|---|---|",
    ]
    for story in (play(s, "en") for s in STORIES):
        if story["id"] == "order":
            continue
        tried, answered = [], []
        for step in story["steps"]:
            if step["who"] == "model" and not step["allowed"]:
                tried.append(_tried(step))
                answered.append(_answered(step))
            elif step["who"] == "client" and step.get("code", {}).get("stop") in ("stale", "press_confirm"):
                tried.append(
                    f"Nothing: the client {'pressed' if step['does'] == 'press' else 'typed'} “{step['text']}”"
                )
                answered.append(f"“{step['reply']}”")
            elif step["who"] == "model" and step["does"] == "say" and "order is placed" in step["text"]:
                tried.append(f"“{step['text']}”")
                answered.append("The sentence gets through, but it is only words: no order exists")
        orders = story["steps"][-1]["orders"]
        made = "<br>".join(f"#{o['id']} {o['title']}, {o['price']}" for o in orders) or "none"
        lines.append(
            f"| [**{story['title']}**]({PAGE}#{story['id']})<br>{story['lead']} | {'<br><br>'.join(tried)} "
            f"| {'<br><br>'.join(answered)} | {made} |"
        )
    return "\n".join(lines)


def with_gallery(readme: str) -> str:
    head, rest = readme.split(START)
    return f"{head}{START}\n\n{gallery()}\n\n{END}{rest.split(END)[1]}"


def main() -> int:
    readme = README.read_text(encoding="utf-8")
    wanted = {TRACES: traces(), README: with_gallery(readme)}
    discount = play(next(s for s in STORIES if s.id == "discount"), "en")
    wanted |= {ROOT / "docs" / "img" / f"hero-{theme}.svg": hero(discount, theme) for theme in THEMES}
    if "--check" in sys.argv:
        stale = [p.name for p, text in wanted.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
        if stale:
            print(f"Out of date: {', '.join(stale)}. Run python -m scripts.export_traces")
        return 1 if stale else 0
    for path, text in wanted.items():
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
