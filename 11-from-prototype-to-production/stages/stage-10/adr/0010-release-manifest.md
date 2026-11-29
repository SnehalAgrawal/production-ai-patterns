# ADR-0010: A release manifest pins everything that shapes an answer

Status: accepted
Stage: 10

## Context

The provider retires the model snapshot the assistant uses on 2026-11-20. Nobody chose to change the model, and it
is changing anyway. The new snapshot answers globex's refund question without its 14-day limit, and every runtime
check passes that answer.

## Decision

- A release manifest pins the prompt version and model snapshot of every role, the tool schemas and the workflow
  code (SHA-256), each tenant's index version and the evaluation set (SHA-256). Every request record, ledger row and
  approval names the release that served it.
- A candidate runs the evaluation set against both tenants in the background. If it passes, it serves new
  conversations at a 10% share, assigned per conversation so that no conversation changes release mid-way, and is
  then promoted.
- Activating any earlier release is a change of reference, after a preflight: no retired model, every index present.
- A model the price table doesn't cover is refused at release time: a new snapshot needs a new row in the price table
  (found when the first candidate's gate crashed on an unpriced model).

## Consequences

Pinning turns every retirement into a scheduled migration. Little here is new: the versions on every record (stage 1)
and the evaluation set (stage 2) are what make it work. A conversation still open on a superseded release follows the
active one at its next turn.
