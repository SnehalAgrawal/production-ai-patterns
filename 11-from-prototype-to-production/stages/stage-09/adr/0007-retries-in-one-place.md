# ADR-0007: Retry provider errors in one place, with a breaker and a degraded mode per step

Status: accepted
Stage: 7

## Context

At 9:02 the provider started answering "overloaded". Each model call was retried by the client library (2 retries,
its default) inside the handler's own loop (3 attempts, added at launch): up to 9 attempts per call, multiplying the
load on a provider that was already failing, and every customer got an error.

## Decision

- Provider errors are retried only in `llm.chat()`: the client library's retries are off and the handler's loop is
  gone. At most 2 attempts per call, inside what is left of the request's deadline. A rate limit is retried only if
  its reset comes before that.
- A circuit breaker per process opens after 4 consecutive "overloaded" answers, for 30 s, then lets one probe
  through.
- A degraded mode per step: without a route or a draft, the customer gets the matching help-center sections without
  a generated answer; a step that would lead to an action (the duplicate-charge explanation before a refund offer)
  holds and hands over instead of guessing.

## Consequences

Degraded modes are features nobody uses until the bad day, so they need a test that exercises them (p07). The
breaker can keep a request degraded for up to 30 s after the provider recovers. The agent loop's single retry of a
timed-out tool call stays: it retries billing, not the provider.
