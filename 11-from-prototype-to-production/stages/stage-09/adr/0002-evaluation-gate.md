# ADR-0002: A frozen evaluation set gates every release

Status: accepted
Stage: 2

## Context

Customers were told a refund window the help center doesn't give, and every runtime check passed: the reply's only
number was in its cited section. Nothing recorded so far can say whether a change made answers worse.

## Decision

- A definition of "correct" per question, as the facts a correct answer must contain, in `eval_set.json`. The cases
  come from sampled production traces and were labelled by hand, and the set is frozen before anyone tunes against
  it. It grows only by adding confirmed failures.
- Every release of a prompt, a model or the index runs the set under the current and the candidate versions. A
  candidate that fails any case that passes now is refused.
- A person reads a weekly sample of production replies, and every confirmed failure becomes a case.

## Consequences

Each release costs one run of the set (here, 2 × 6 model calls). The weekly read costs someone's time every week,
and can't be skipped: the set only measures what it covers.
