# ADR-0007-D1: Not yet: a second provider

Status: deferred
Stage: 7
Revisit-check: provider_overloaded_minutes_30d > 60
Guards: none

## Context

A fallback model is a different system with its own failure modes, and it needs the same evaluation as the primary
before it serves a single customer.

## Decision

One provider. Outages are handled by the breaker and the degraded modes.

## Consequences

During an outage, customers get help-center sections, not answers.

## Revisit when

The provider is overloaded for more than an hour in a month, and a candidate has passed the release gate.
