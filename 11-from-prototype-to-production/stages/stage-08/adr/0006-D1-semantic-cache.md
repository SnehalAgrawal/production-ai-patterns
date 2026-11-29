# ADR-0006-D1: Not yet: a semantic cache

Status: deferred
Stage: 6
Revisit-check: repeated_question_share_7d > 0.3 and eval_wrong_hit_cases >= 20
Guards: semantic_cache.py, cache.py

## Context

A semantic cache returns a stored answer for a question that is merely similar, which can be a fluent answer to a
question nobody asked (Article #49 measured wrong hits). The evaluation set has no labelled pairs that a cache must
not confuse, so a wrong hit couldn't be told from a right one.

## Decision

No semantic cache. For reuse, the provider's prompt cache comes first, with the prompt ordered from stable to
volatile.

## Consequences

Repeated questions still cost a model call each.

## Revisit when

More than 30% of a week's questions repeat an earlier one, and the evaluation set has at least 20 labelled pairs
that a cache must not confuse.
