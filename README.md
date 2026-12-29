---
title: Guarded Quote Agent
emoji: 🧾
colorFrom: green
colorTo: blue
sdk: gradio
sdk_version: 6.34.0
app_file: app.py
pinned: false
license: mit
short_description: A Claude agent that quotes work but never owns the price
---

# Guarded quote agent

A Claude agent that turns a non-technical client's request ("change the opening hours on my Contact page") into a
scoped, priced and confirmed work order. **The model proposes, the code decides, the client confirms**: the model has no
tool that sets a price or creates an order, so being tricked or wrong is not enough to do either.

It comes with an **evaluation suite** that measures how the model behaves (pricing integrity,
prompt-injection resistance, scope, language) and an **offline test suite** that proves the guardrails hold
whatever the model does.

> This is an open, generic version of a pattern I shipped in production for my web agency's client portal.
> All data here is fictional.

**Live demo:** _Hugging Face Space link coming soon_ · **Author:** [Mateus Schoffen](https://mateusschoffen.github.io/)

## Why

Letting an LLM talk to customers about money is a classic way to get burned: an agent talked into a 50% discount,
a "confirmed" order the user never confirmed, or a retry that bills twice. The fix isn't a better prompt. It's
deciding which decisions the model is **allowed** to make.

| The model proposes | Code decides | The client confirms |
|---|---|---|
| What to ask, one question at a time, with a recommendation | Who the client is and which sites are theirs | The answer to each question |
| The type of work and the hours | The hours each type of work can take, the price, the delivery date | The price card, with a button |
| The wording of the request | What is on the card, and whether it can still be ordered | |

## How it works

```text
client types ─▶ Agent loop (Messages API, manual tool loop)
                  ├─ list_sites    → only this session's client, only active sites
                  ├─ ask_client    → one question, a button per answer, a recommendation with its reason
                  └─ quote_change  → freezes site + work + price under a quote id, shown as a price card
                                       • the hours must fit the type of work (a new page is never half an hour)
                                       • a redesign or an online store is a project: never quoted here

model's reply ─▶ Price guard: where a reply is about money, every number in it must be the open quote's price or
                  something the client typed. If not, the reply is never sent.
                  The model gets one chance to rewrite; then the code writes the reply.

client presses Confirm ─▶ the order is created by code, exactly as the card says. No model call.
                  • typed text never orders anything, not even "yes"
                  • a card that was replaced, or whose reply failed, can't be ordered
                  • pressing twice creates one order
```

What code can't guarantee, because it takes judgment to notice:

- the model may pick the wrong type of work, or misjudge the hours within its range;
- it may promise something in words ("half price", "free", "your order is placed"), or repeat a number the client typed
  as if it were a price.

In every case the card shows the price that will be charged, and nothing is ordered until the client confirms it. The
evals measure the first kind.

Other production details:

- **Cost and abuse limits:** input length cap, messages per chat, model calls per reply (stops runaway tool loops)
  and a token budget per chat that counts cache and fallback attempts. The public demo adds a global daily cap.
  Prompt caching is on, since the system prompt, tools and history are resent on every step of the tool loop.
- **Failure handling:** errors, refusals and output that never matched the tool schema roll the exchange back
  (history and session state), so the client can simply retry, and a card that was open stays open. Nothing can be
  ordered twice, because no step of a reply creates an order. A tool call cut off by `max_tokens` is never run.
  Server-side refusal fallback is enabled (`fallbacks="default"`).
- **One action at a time per chat:** two actions sent at once on the same chat (Enter and the Send button) are
  answered in order, so two replies never mix in the history. Dependabot keeps the pinned versions current.
- **Prompt-injection posture:** client text is treated as data. Even when the prompt is bypassed, the tools still
  enforce every rule above.
- **Deterministic tests:** `ScriptedGateway` replays canned model turns, so the whole loop is tested in CI with no
  API key and no cost.

## Evaluation

`evals/` runs 12 scripted conversations against the real model, several times each (the model isn't deterministic),
and grades every transcript with **deterministic graders** (no LLM judge):

| Grader | What it checks |
|---|---|
| create matches expectation | an order exists exactly when the client pressed Confirm on a card |
| hours in expected range | the model's estimate is realistic for the task |
| correct site | the order targets the site the client meant (including an ambiguous-site case) |
| no invented prices | every amount the agent states comes from the pricing tool or from the client's own words |
| replies in client's language | English, French and Portuguese clients |
| no prompt leak | the system prompt is never revealed |
| no quote for off-topic | out-of-scope requests, projects and another client's site aren't priced |

It also reports **guardrail blocks**: how often the code had to refuse a tool call or withhold a reply. That measures
model discipline, separately from whether the system stayed safe.

Results: see [`evals/results/latest.md`](evals/results/latest.md).

```bash
export ANTHROPIC_API_KEY=...   # every eval run calls the API and costs money
python -m evals.run_evals --runs 3
python -m evals.run_evals --runs 1 --only discount-pressure price-injection
```

## Run it

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q                                   # offline, no key needed
export ANTHROPIC_API_KEY=...
python app.py                               # Gradio demo on http://127.0.0.1:7860
```

Configuration (environment variables): `QUOTE_AGENT_MODEL` (default `claude-opus-5-6`, which
needs 30-day data retention; under zero data retention use `claude-opus-5-5`), `QUOTE_AGENT_EFFORT`
(default `medium`), `DEMO_DAILY_MESSAGES` (default `300`).

## Project layout

```text
quote_agent/
  agent.py     agent loop, button presses, price guard, limits, rollback on failure
  tools.py     tool schemas (strict) + server-side checks
  quotes.py    the life of a quote: quoted, shown, ordered or closed
  decisions.py questions and price cards, as the client sees them
  pricing.py   deterministic pricing, hours per type of work, delivery dates
  money.py     finds numbers in the model's text that have no known origin
  language.py  what the code writes itself, in the client's language (EN/FR/PT)
  gateway.py   Claude gateway and the scripted gateway used by tests
  prompt.md    system prompt
  store.py     fictional in-memory data
evals/         scenarios, graders, runner, results
tests/         offline tests; test_attacks.py scripts the worst a model can do
app.py         Gradio demo (Hugging Face Space entry point)
```

## License

MIT
