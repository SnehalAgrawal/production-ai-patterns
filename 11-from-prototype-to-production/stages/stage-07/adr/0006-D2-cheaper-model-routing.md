# ADR-0006-D2: Not yet: routing easy questions to a cheaper model

Status: deferred
Stage: 6
Revisit-check: eval_cases_with_difficulty >= 50
Guards: none

## Context

Sending easy questions to a cheaper model needs a way to tell easy from hard, and a way to check that the cheaper
model's answers are good enough. The evaluation set has neither.

## Decision

One drafting model for every help-center question.

## Consequences

Easy questions cost as much as hard ones.

## Revisit when

The evaluation set labels at least 50 cases as easy or hard, so a router and a cheaper model can be checked against
it through the release gate.
