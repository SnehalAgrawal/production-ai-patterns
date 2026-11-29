# ADR-0001-D1: Not yet: a queue and workers

Status: superseded by ADR-0008
Stage: 1
Revisit-check: requests_over_60s > 0
Guards: jobs.py, worker.py

## Context

Every request finishes in a few seconds. Nothing the service does outlives a request.

## Decision

We will not add a queue or background workers.

## Consequences

No duplicates, leases or dead letters to operate. Work that outgrows a request would have nowhere to go.

## Revisit when

A request runs longer than the platform's 60-second timeout.
