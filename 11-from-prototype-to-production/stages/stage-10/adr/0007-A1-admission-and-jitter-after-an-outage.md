# ADR-0007-A1: Admit load back gradually after an outage, and spread the clients who waited

Status: accepted
Stage: 7

## Context

ADR-0007 made an outage survivable: retries in one place, a breaker, degraded replies. It said nothing about the
moment the provider comes back. Every customer who got a degraded reply tries again on their app's own timer, and
the system admitted all of them at once. The provider's limit is per account (20 calls a minute here), so the first
seconds after recovery used the whole minute, and every turn after that reached the provider only to be refused.
Each refused turn was degraded again, and its app came back on the same timer.

## Decision

- The provider's Retry-After holds for every instance: a rate-limit error pauses all model calls until the window
  resets. They fail at once, without reaching the provider. (The gateway's own retry of a rate limit, when its reset
  comes before the caller's deadline, stays.)
- After recovery (a breaker closing after being open, or a pause ending), the edge admits chat turns to the model at
  a ramp: 1 a second, growing by 1 each second with no refusal, halved on one, ending at 10. Counted in the shared
  store, for every instance together.
- A turn not admitted gets the degraded reply without a model call. Every degraded reply tells the app when to try
  again: the time left of the pause, or 10 s, plus a jitter of 0 to 10 s.

## Consequences

Fewer refusals and fewer paid calls wasted on turns that end degraded anyway, at the price of a slower drain: the
ramp leaves some of the first minute unused (Article #53 measured the same trade). The app is told when to come back,
but a client that ignores `retry_after_s` is still admitted only at the ramp's pace. The ramp's numbers are this
demo's, not tuned to any provider: a real provider's recovery behaviour isn't published.
