# ADR-0003: Read-only tools, fixed workflows first, an agent loop for the rest

Status: accepted
Stage: 3

## Context

Customers ask "Why was I charged twice in October?". The help center can't answer that; the payment records can.

## Decision

- Read-only tools for payments and refund status. The customer comes from the session, never from the model's
  arguments: a tool refuses arguments it doesn't declare. A charge id is accepted only if the run saw it in the
  customer's own payments. `tools.py` is the only code that reaches billing.
- An orchestration module routes each question. Known kinds get fixed workflows written as code: a duplicate charge
  is found by code, and the model only explains it. An agent loop, at most 5 model calls, handles billing questions
  whose next step depends on what the last one found. Every reply about records is checked against the records the
  model was shown.

## Consequences

The assistant now holds private data and reads text it didn't write (tool results, help-center articles). Before it
also gets a way to send data out (rendered links or images, outbound email), that combination needs the controls in
Article #39. A tool call that timed out is retried once by the agent loop.
