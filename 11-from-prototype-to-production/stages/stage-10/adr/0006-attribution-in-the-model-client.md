# ADR-0006: Attribute and price every model call in the one function that makes them

Status: accepted
Stage: 6

## Context

The model bill doubled, and finance asks for a cut. Nothing recorded so far says which feature or which prompt
version the money goes to, or what a successful task costs.

## Decision

- `llm.chat()` tags every call with its feature, step, prompt version and workload, prices it from a versioned table
  kept identical to the provider's price list for the period, and writes a ledger row, failed calls included.
- It enforces a budget of 8 model calls per run; a run that would exceed it is handed to a person.
- GET /admin/costs reports spend by feature and prompt version, and a cost per successful task.
- Then the levers, in order of risk to quality (Article #36). Lever 1, stop paying for work nobody uses, applies
  now: the title call for each new conversation cost money, and nothing read its output, so it's removed. Sending
  less, writing less and reusing what repeats come next, each through the release gate. Moving work that can wait to
  a provider's batch API comes with the background path (stage 8).

## Consequences

`chat()` is now a gateway in all but name, and still a module in this process (ADR-0001-D3 still holds). Every
record carries more fields, and the price table needs someone to keep it current. Retries inside the client library
are invisible to the ledger; under rate limiting, it would count fewer calls than the provider bills.
