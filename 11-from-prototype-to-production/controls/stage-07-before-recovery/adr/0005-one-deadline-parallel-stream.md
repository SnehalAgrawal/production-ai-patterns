# ADR-0005: One deadline per request, parallel lookups, a streamed reply checked per sentence

Status: accepted
Stage: 5

## Context

Customers say the chat feels slow, and someone proposes a faster model. The trace's spans break the wait down: the
help-center reply waits 2.5 s for its first visible text (router, search, then the whole draft), the duplicate-charge
answer takes 4.0 s with its two refund-status lookups one after the other, and a slow billing call makes a customer
wait as long as billing does (28 s here) because every call has its own 30-second timeout.

## Decision

- One deadline per chat request, 10 s, passed down: every call gets what is left of it, and a retry is skipped when
  there is no time for it. Running out returns 504.
- Independent lookups run at the same time (the refund status of each duplicated charge).
- The help-center reply streams. Each sentence is checked against the retrieved sections before it is shown; at the
  first sentence that fails, showing stops and a notice says the rest was withheld (Article #19's third policy).

## Consequences

A deadline turns some slow successes into failures. That's a product decision, so the 10 s has an owner. A sentence
that passes its check is not shown to be right.
