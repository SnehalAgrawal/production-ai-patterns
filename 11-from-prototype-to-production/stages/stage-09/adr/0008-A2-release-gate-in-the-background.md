# ADR-0008-A2: The release gate is background work too

Status: accepted
Stage: 8

## Context

The release gate runs the evaluation set twice (current and candidate), through the same orchestration customers
get: a router call and a drafter call per case. Since stage 3 that is more model calls than the provider's
per-minute limit allows, so the gate's own later calls failed, and the gate counted them as wrong answers. Run inside
the release request, it also competed with chat for the interactive limit, and customers asking in the same minute
got errors.

## Decision

- A case whose run produced no model answer is "not evaluated", never "wrong"; a gate with any such case refuses as
  incomplete and lists them (a fix carried back to stage 2's evaluator).
- A release request returns 202. The gate runs in the background, through the bulk lane (ADR-0008: background calls
  that use the interactive limits go there), and finishes the release as active or refused.

## Consequences

A release takes minutes, not seconds, and its outcome is read from the release record. The gate runs in the process
that received the request: a restart loses a gate in progress, and the release must be requested again.
