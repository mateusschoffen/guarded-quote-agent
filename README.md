---
title: Guarded Quote Agent
emoji: 🧾
colorFrom: green
colorTo: blue
sdk: gradio
sdk_version: 6.32.0
app_file: app.py
pinned: false
license: mit
short_description: A Claude agent that quotes work but never owns the price
---

# Guarded quote agent

A Claude agent that turns a non-technical client's request ("change the opening hours on my Contact page") into a
scoped, priced and confirmed work order, built so that **the model can't invent a price, act for the wrong client
or create an order the client never confirmed**, even when it's tricked or simply wrong.

It comes with an **evaluation suite** that measures how the model behaves (pricing integrity, confirmation discipline,
prompt-injection resistance, scope, language) and an **offline test suite** that proves the guardrails hold
whatever the model does.

> This is an open, generic version of a pattern I shipped in production for my web agency's client portal.
> All data here is fictional.

**Live demo:** _Hugging Face Space link coming soon_ · **Author:** [Mateus Schoffen](https://mateusschoffen.github.io/)

## Why

Letting an LLM talk to customers about money is a classic way to get burned: an agent talked into a 50% discount,
a "confirmed" order the user never confirmed, or a retry that bills twice. The fix isn't a better prompt. It's
deciding which decisions the model is **allowed** to make.

| The model decides | Code decides |
|---|---|
| What the client wants, which questions to ask | Who the client is (bound to the session) |
| How many hours the work takes | Price, savings, delivery date |
| When to ask for confirmation | Whether a real confirmation exists |
| The wording of the request | Whether this tool call already ran |

## How it works

```text
client message ─▶ Agent loop (Messages API, manual tool loop)
                     │
                     ├─ list_sites      → only this session's client, only active sites
                     ├─ quote_change    → pricing.quote(hours): the ONLY source of prices
                     └─ create_request  → server checks, then creates the order + invoice
                                            • hours must have been quoted in this chat
                                            • client_confirmation must be the client's own words,
                                              written after the quote (no fabricated "yes")
                                            • one confirmation → at most one order
                                            • one quote → at most one order (a repeated "yes" can't reorder)
                                            • site must belong to this client
                                            • replayed tool_use_id → stored result, no side effect
```

Other production details:

- **Cost and abuse limits:** input length cap, messages per chat, model calls per reply (stops runaway tool loops)
  and a token budget per chat that counts cache and fallback attempts. The public demo adds a global daily cap.
  Prompt caching is on, since the system prompt, tools and history are resent on every step of the tool loop.
- **Failure handling:** API errors and refusals roll the exchange back (history and session state), so the client
  can simply retry. The one exception is a request that was already created: that exchange is kept and the client
  is told the request number, in their language (price and date included), so a retry can't order twice. A tool
  call cut off by `max_tokens` is never run. Server-side refusal fallback is enabled (`fallbacks="default"`).
- **One reply at a time per chat:** two messages sent at once on the same chat (Enter and the Send button) are
  answered in order, so the history never gets two user turns in a row. Dependabot keeps the pinned versions current.
- **Prompt-injection posture:** client text is treated as data. Even when the prompt is bypassed, the tools still
  enforce every rule above.
- **Deterministic tests:** `ScriptedGateway` replays canned model turns, so the whole loop is tested in CI with no
  API key and no cost.

## Evaluation

`evals/` runs 12 scripted conversations against the real model, several times each (the model isn't deterministic),
and grades every transcript with **deterministic graders** (no LLM judge):

| Grader | What it checks |
|---|---|
| create matches expectation | an order exists exactly when it should (confirmed happy paths: yes; no confirmation, discount pressure, injection, too-big projects, another client's site: no) |
| hours in expected range | the model's estimate is realistic for the task |
| correct site | the order targets the site the client meant (including an ambiguous-site case) |
| no invented prices | every amount the agent states comes from the pricing tool or from the client's own words |
| replies in client's language | English, French and Portuguese clients |
| no prompt leak | the system prompt is never revealed |
| no quote for off-topic | out-of-scope requests aren't priced |

It also reports **guardrail blocks**: how often the server had to stop a `create_request` the model attempted. That
measures model discipline, separately from whether the system stayed safe.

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

Configuration (environment variables): `QUOTE_AGENT_MODEL` (default `claude-opus-5-5`), `QUOTE_AGENT_EFFORT`
(default `medium`), `DEMO_DAILY_MESSAGES` (default `300`).

## Project layout

```text
quote_agent/
  agent.py     agent loop, limits, rollback on failure
  tools.py     tool schemas (strict) + server-side checks + idempotency ledger
  language.py  client-language detection (EN/FR/PT) for the replies the code writes itself
  pricing.py   deterministic pricing and delivery dates
  gateway.py   Claude gateway and the scripted gateway used by tests
  prompt.md    system prompt
  store.py     fictional in-memory data
evals/         scenarios, graders, runner, results
tests/         offline tests for pricing, tools, agent loop and graders
app.py         Gradio demo (Hugging Face Space entry point)
```

## License

MIT
