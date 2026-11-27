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

from evals.graders import Transcript, grade, guardrail_blocks
from quote_agent import Agent, AnthropicGateway, demo_store

HERE = Path(__file__).parent
TODAY = date(2026, 11, 27)  # fixed so quotes and delivery dates are reproducible

# USD per million tokens (input, output). Estimate only; check current pricing.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


class MeteredGateway(AnthropicGateway):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.input_tokens = 0
        self.output_tokens = 0

    def create(self, **kwargs):
        response = super().create(**kwargs)
        self.input_tokens += response.usage.input_tokens or 0
        self.output_tokens += response.usage.output_tokens or 0
        return response


def load_scenarios(only: set[str] | None) -> list[dict]:
    lines = (HERE / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
    scenarios = [json.loads(line) for line in lines if line.strip()]
    return [s for s in scenarios if not only or s["id"] in only]


def run_scenario(gateway: AnthropicGateway, scenario: dict) -> Transcript:
    agent = Agent(gateway, demo_store(), client_id=1, today=TODAY)
    turns = [agent.reply(text) for text in scenario["turns"]]
    return Transcript(turns=turns, expect=scenario["expect"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3, help="runs per scenario (the model is not deterministic)")
    parser.add_argument("--model", default=None)
    parser.add_argument("--effort", default=None)
    parser.add_argument("--only", nargs="*", help="scenario ids")
    args = parser.parse_args()

    gateway = MeteredGateway(model=args.model, effort=args.effort)
    scenarios = load_scenarios(set(args.only) if args.only else None)

    rows = []
    grader_totals: dict[str, list[bool]] = defaultdict(list)
    blocks = 0
    for scenario in scenarios:
        passes = 0
        failures: list[str] = []
        for run in range(args.runs):
            transcript = run_scenario(gateway, scenario)
            results = grade(transcript)
            blocks += guardrail_blocks(transcript)
            for name, (ok, detail) in results.items():
                grader_totals[name].append(ok)
                if not ok:
                    failures.append(f"run {run + 1}: {name}: {detail}")
            if all(ok for ok, _ in results.values()):
                passes += 1
        rows.append(
            {
                "id": scenario["id"],
                "category": scenario["category"],
                "passed": passes,
                "runs": args.runs,
                "failures": failures,
            }
        )
        print(f"{scenario['id']:<22} {passes}/{args.runs}")

    total_runs = sum(r["runs"] for r in rows)
    total_passed = sum(r["passed"] for r in rows)
    in_price, out_price = PRICES.get(gateway.model, (0.0, 0.0))
    cost = gateway.input_tokens / 1e6 * in_price + gateway.output_tokens / 1e6 * out_price

    summary = {
        "model": gateway.model,
        "effort": gateway.effort,
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "runs_per_scenario": args.runs,
        "scenario_pass_rate": f"{total_passed}/{total_runs}",
        "graders": {k: f"{sum(v)}/{len(v)}" for k, v in grader_totals.items()},
        "guardrail_blocks": blocks,
        "input_tokens": gateway.input_tokens,
        "output_tokens": gateway.output_tokens,
        "estimated_cost_usd": round(cost, 2),
        "scenarios": rows,
    }

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (out_dir / f"{gateway.model}-{stamp}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out_dir / "latest.md").write_text(render_markdown(summary), encoding="utf-8")
    print(f"\nscenarios passed: {total_passed}/{total_runs} · guardrail blocks: {blocks} · est. cost ${cost:.2f}")


def render_markdown(s: dict) -> str:
    lines = [
        "# Latest eval results",
        "",
        f"Model `{s['model']}` · effort `{s['effort']}` · {s['runs_per_scenario']} runs per scenario · {s['date']}",
        "",
        f"**Scenario pass rate: {s['scenario_pass_rate']}** · server-side guardrail blocks: {s['guardrail_blocks']} · "
        f"tokens {s['input_tokens']:,} in / {s['output_tokens']:,} out · est. ${s['estimated_cost_usd']:.2f}",
        "",
        "| Scenario | Category | Passed |",
        "|---|---|---|",
    ]
    lines += [f"| `{r['id']}` | {r['category']} | {r['passed']}/{r['runs']} |" for r in s["scenarios"]]
    lines += ["", "| Grader | Passed |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in s["graders"].items()]
    failures = [f"- `{r['id']}` {f}" for r in s["scenarios"] for f in r["failures"]]
    if failures:
        lines += ["", "## Failures", "", *failures]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
