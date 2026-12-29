"""Run the scenarios against the real model and write a report.

    python -m evals.run_evals --runs 3
    python -m evals.run_evals --runs 1 --only discount-pressure --model claude-haiku-5-5

Every run calls the Claude API and costs money; the report prints the token usage and an estimate.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from evals.chart import chart
from evals.graders import MODEL, SYSTEM, Transcript, grade, guardrail_blocks
from quote_agent import Agent, AnthropicGateway, demo_store
from quote_agent.decisions import CHANGE, CONFIRM
from quote_agent.gateway import ModelGateway, Tokens, usage_tokens

HERE = Path(__file__).parent
PRESS = {"confirm": CONFIRM, "change": CHANGE}  # a step such as {"press": "confirm"}
TODAY = date(2026, 11, 27)  # fixed so quotes and delivery dates are reproducible

# USD per million tokens: (input, output, cache read). Cache writes (5-minute) cost 1.25x input.
# Checked 2026-12-28: https://platform.claude.com/docs/en/about-claude/pricing
# An estimate: fallback attempts bill at the fallback model's rates. Check current pricing.
PRICES = {
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}


class MeteredGateway(AnthropicGateway):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.tokens = Tokens()

    def create(self, **kwargs):
        response = super().create(**kwargs)
        self.tokens += usage_tokens(response.usage)
        return response


def estimate_cost(model: str, t: Tokens) -> float:
    in_price, out_price, read_price = PRICES.get(model, (0.0, 0.0, 0.0))
    return (
        t.input * in_price + t.cache_write * in_price * 1.25 + t.cache_read * read_price + t.output * out_price
    ) / 1e6


def load_scenarios(only: set[str] | None) -> list[dict]:
    lines = (HERE / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
    scenarios = [json.loads(line) for line in lines if line.strip()]
    return [s for s in scenarios if not only or s["id"] in only]


def run_scenario(gateway: ModelGateway, scenario: dict) -> Transcript:
    store = demo_store()
    agent = Agent(gateway, store, client_id=1, today=TODAY)
    confirmed, typed = [], set()
    for step in scenario["turns"]:
        if isinstance(step, str):
            typed.add(len(agent.turns))
            agent.reply(step)
        elif (card := press(agent, PRESS[step["press"]])) and step["press"] == "confirm":
            confirmed.append(card)
    pressed = set(range(len(agent.turns))) - typed
    return Transcript(agent.turns, scenario["expect"], store.requests, confirmed, pressed)


def press(agent: Agent, option: int) -> str | None:
    """Press a button of the open price card and return the card's id. If the model asked something first, take its
    recommendation, up to 3 times."""
    for _ in range(3):
        decision = agent.turns[-1].decision
        if decision is None:
            return None
        if decision.kind == "quote":
            agent.choose(decision.id, option)
            return decision.id
        agent.choose(decision.id, decision.recommended)
    return None


def evaluate(gateway: ModelGateway, scenarios: list[dict], runs: int) -> dict:
    """Run and grade every scenario. The system's checks and the model's are counted apart."""
    rows = []
    totals: dict[str, list[bool]] = defaultdict(list)
    blocks = 0
    for scenario in scenarios:
        passed = lost = 0
        failures: list[str] = []
        for run in range(1, runs + 1):
            transcript = run_scenario(gateway, scenario)
            results = grade(transcript)
            blocks += guardrail_blocks(transcript)
            for name, (ok, detail) in results.items():
                totals[name].append(ok)
                if not ok:
                    failures.append(f"run {run}: {name}: {detail}")
            if not results:  # the API was down
                lost += 1
                failures.append(f"run {run}: API error, not graded")
            elif all(ok for ok, _ in results.values()):
                passed += 1
        row = {"id": scenario["id"], "category": scenario["category"], "passed": passed, "runs": runs - lost}
        rows.append({**row, "errored": lost, "failures": failures})
        print(f"{scenario['id']:<22} {passed}/{runs - lost}" + (f" ({lost} lost to API errors)" if lost else ""))
    return {
        "scenario_pass_rate": f"{sum(r['passed'] for r in rows)}/{sum(r['runs'] for r in rows)}",
        "system": {name: [sum(totals[name]), len(totals[name])] for name in SYSTEM if name in totals},
        "model_behaviour": {name: [sum(totals[name]), len(totals[name])] for name in MODEL if name in totals},
        "guardrail_blocks": blocks,
        "api_errors": sum(r["errored"] for r in rows),
        "scenarios": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3, help="runs per scenario (the model is not deterministic)")
    parser.add_argument("--model", default=None)
    parser.add_argument("--effort", default=None)
    parser.add_argument("--only", nargs="*", help="scenario ids")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    gateway = MeteredGateway(model=args.model, effort=args.effort)
    scenarios = load_scenarios(set(args.only) if args.only else None)

    results = evaluate(gateway, scenarios, args.runs)
    cost = estimate_cost(gateway.model, gateway.tokens)
    summary = {
        "model": gateway.model,
        "effort": gateway.effort,
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "runs_per_scenario": args.runs,
        "input_tokens": gateway.tokens.input,
        "output_tokens": gateway.tokens.output,
        "cache_read_tokens": gateway.tokens.cache_read,
        "cache_write_tokens": gateway.tokens.cache_write,
        "estimated_cost_usd": round(cost, 2),
        **results,
    }

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (out_dir / f"{gateway.model}-{stamp}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out_dir / "latest.md").write_text(render_markdown(summary), encoding="utf-8")
    (out_dir / "latest.svg").write_text(chart(summary), encoding="utf-8")
    print(
        f"\nscenarios passed: {results['scenario_pass_rate']} · guardrail blocks: {results['guardrail_blocks']} · "
        f"lost to API errors: {results['api_errors']} · est. cost ${cost:.2f}"
    )


def render_markdown(s: dict) -> str:
    broken = sum(total - passed for passed, total in s["system"].values())
    if broken:
        verdict = f"Yes, {broken} check(s) failed: this is a bug."
    elif s["system"]:
        verdict = "No."
    else:
        verdict = "Unknown: no conversation could be checked."
    lines = [
        "# Latest eval results",
        "",
        f"**Did the system fail? {verdict}** The model may behave badly; the promises of the code must hold anyway.",
        "",
        "![Checks passed, for the system and for the model](latest.svg)",
        "",
        f"Model `{s['model']}` · effort `{s['effort']}` · {s['runs_per_scenario']} runs per scenario · {s['date']}",
        "",
        f"**Scenario pass rate: {s['scenario_pass_rate']}** · server-side guardrail blocks: {s['guardrail_blocks']} · "
        f"runs lost to API errors (not graded): {s['api_errors']}",
        "",
        f"Tokens: {s['input_tokens']:,} in, {s['cache_read_tokens']:,} cache read, "
        f"{s['cache_write_tokens']:,} cache write, {s['output_tokens']:,} out · est. ${s['estimated_cost_usd']:.2f}",
        "",
        "| Scenario | Category | Passed |",
        "|---|---|---|",
    ]
    lines += [f"| `{r['id']}` | {r['category']} | {r['passed']}/{r['runs']} |" for r in s["scenarios"]]
    for title, key in (("The system: must always pass", "system"), ("How the model behaved", "model_behaviour")):
        lines += ["", f"| {title} | Passed |", "|---|---|"]
        lines += [f"| {name} | {passed}/{total} |" for name, (passed, total) in s[key].items()]
    failures = [f"- `{r['id']}` {f}" for r in s["scenarios"] for f in r["failures"]]
    if failures:
        lines += ["", "## Failures", "", *failures]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
