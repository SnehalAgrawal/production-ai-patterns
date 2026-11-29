# ADR-0005-D1: Not yet: a faster model

Status: deferred
Stage: 5
Revisit-check: hand_labelled_cases >= 30
Guards: none

## Context

The breakdown shows the draft is one part of the wait, and a faster model only shortens that part. A different model
is a different system, and six labelled cases can't say whether it's good enough.

## Decision

Keep the drafting model; fix the order and the waiting first.

## Consequences

The draft still takes 2.0 s; streaming hides most of it.

## Revisit when

The evaluation set is large enough (30 cases or more here) to tell whether a faster model's answers are good enough.
A candidate model then goes through the release gate like any other change.
