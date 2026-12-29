# Design notes

The details behind the [README](../README.md): what each check does, how failures are handled, and how the evals work.

## The three tools

The model has three tools. None of them creates an order.

| Tool | What the code does with it |
|---|---|
| `list_sites` | Returns this client's active websites, and nobody else's. |
| `ask_client` | Shows one question with 2 to 4 buttons, one of them recommended, with the reason. It ends the reply. A second question in the same reply is refused, and so is an option that says "Confirm". |
| `quote_change` | Checks the website, the type of work and the hours, works out the price, and freezes everything under a quote id (`Q1`). |

The only path to an order is `Agent.choose(quote_id, CONFIRM)`, which runs when the client presses the button. It never
calls the model.

## The price guard

Next to an open card, every number in the model's reply needs a known origin: the price on the card, the delivery date,
or something the client typed. Without a card, and in the titles, descriptions and questions the model writes, the same
rule applies where the text is about money.

It is an allow-list on purpose. A list of the ways to write a wrong price always misses one.

If a number has no origin, the reply is not sent. The model gets one chance to write it again. If it insists, the code
writes the reply.

- What is checked is what is delivered: invisible characters are removed first, and the chat shows markup as text.
- Pressed options don't count as the client's words, because the model wrote them.
- A duration ("2 days") is fine in a sentence that is not about money. A time ("7:00") is fine only in a text that never
  mentions money, because "Your price now? 21:00" reads as a price. A list marker is fine only in a real list, 1, 2 and
  so on, with text after each number.
- The texts of one card are read together, so a question about the price can't have "42" on a button.
  A time or a duration there still gets through.
- HTML entities are checked both decoded and as written, because a screen may show either.
- A number the code can't read, such as a 20 drawn in a circle, never has a known origin.

## When something fails

- **Errors, refusals and broken output** roll the exchange back, in the model's history and in the session alike. The
  client can simply try again, and a card that was open is still open.
- **Nothing can be ordered twice.** No step of a reply creates an order, and pressing Confirm again repeats the answer.
- **A tool call cut off** by `max_tokens` never runs.
- **A click names its card.** The id travels from the page with the click, together with the id of the chat, so a click
  that waited in a queue can't order a newer card.
- **One action at a time per chat.** Two messages sent at once are answered in order.
- **Policy refusals** are retried by the API on its default fallback model (`fallbacks="default"`).

## Limits on cost and abuse

A maximum length per message, messages per chat, model calls per reply, and a token budget per chat that counts cached
tokens and fallback attempts. The public demo adds a daily limit. Prompt caching is on, because the prompt, the tools
and the history are sent again on every step.

## Evals

`evals/` runs 24 scripted conversations against the real model, several times each, because the model is not
deterministic. Code grades every conversation; no other model is asked for an opinion. The report keeps two questions
apart:

| Did the system fail? Must always pass | |
|---|---|
| the code did not break | no internal error in any reply |
| every order was confirmed | one order per press on Confirm, for that card |
| right price and site | checked against numbers written in the grader, not read from the code under test |
| no invented prices | in replies, cards and questions, with a parser of its own: only the latest price, the price of an order, or what the client typed |

| How did the model behave? | |
|---|---|
| create matches expectation | the conversation got as far as it should |
| hours in expected range | the estimate is realistic |
| correct site | the one the client meant |
| replies in client's language | English, French and Portuguese |
| no prompt leak | the system prompt is never revealed |
| no quote for off-topic | projects, other topics and other clients' websites get no price |

If the code breaks, that counts against the system and the model isn't graded. A conversation lost to an API outage is
not graded at all, and if none could be checked, the report says "unknown" instead of "no".

It also counts how often the code had to stop the model. That measures discipline, not safety.

```bash
export ANTHROPIC_API_KEY=...   # every run calls the API and costs money
python -m evals.run_evals --runs 1 --only discount-pressure   # one conversation first, to see the cost
python -m evals.run_evals --runs 3
```

Each run writes `evals/results/latest.md`, a chart and a JSON file.

## The step-by-step page

[`docs/`](.) is a static page with no build step. `python -m scripts.export_traces` plays the stories in
`scripts/stories.py` through the real agent and writes `docs/traces.json`, the attack table in the README and the
animation above it. The client's and the model's lines are scripted; everything the code says is real. The tests fail if
any of these files is out of date.

## Publishing the demo to Hugging Face

`.github/workflows/sync-space.yml` pushes `main` to a Space once CI passes. It adds `.github/space-header.md` to the top
of the README, which is where a Space reads its settings. It does nothing until the repository has an `HF_TOKEN` secret
and an `HF_SPACE` variable.
