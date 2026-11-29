# ADR-0001-D2: Not yet: a response cache

Status: deferred
Stage: 1
Revisit-check: repeated_question_share_7d > 0.3
Guards: cache.py

## Context

Nobody has asked for lower cost or latency yet, and a cached reply can outlive the help center it was written from.

## Decision

We will not cache replies.

## Consequences

Every question costs a model call.

## Revisit when

More than 30% of a week's questions repeat an earlier one, and cost or latency is a problem someone has named.
