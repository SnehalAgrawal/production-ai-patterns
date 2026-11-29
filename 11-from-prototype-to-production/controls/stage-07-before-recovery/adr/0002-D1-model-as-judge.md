# ADR-0002-D1: Not yet: a model as judge

Status: deferred
Stage: 2
Revisit-check: hand_labelled_cases >= 100
Guards: judge.py

## Context

The evaluation set has six hand-labelled cases. A model's scores can only be trusted after they have been compared
with hand labels on enough cases.

## Decision

Cases are judged by their labelled facts, not by a model.

## Consequences

Every new case needs a person to label it.

## Revisit when

There are at least 100 hand-labelled cases to calibrate a judge against.
