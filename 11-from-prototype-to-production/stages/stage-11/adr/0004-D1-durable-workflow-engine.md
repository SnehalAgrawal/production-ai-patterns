# ADR-0004-D1: Not yet: a durable workflow engine

Status: superseded by ADR-0011-A1
Stage: 4
Revisit-check: approval_wait_p95_hours > 8
Guards: workflow_engine.py

## Context

Approvals are answered within the working day. A row with a status and a resume step holds everything a waiting
refund needs.

## Decision

No workflow engine. The approval row is the state; resume is an endpoint.

## Consequences

No deterministic-code rules or workflow versioning to learn. A wait that outlives a deploy, or a sequence of
timers, would have nowhere good to live.

Reaffirmed at stage 8: the import has many steps, but each is one model call of about ten seconds. Many steps are
not the same as long waits; the queue holds them.

## Revisit when

Approvals routinely wait overnight or for days: the 95th percentile of approval waits passes 8 hours.
