# ADR-0000-A1: Record architecture decisions

Status: accepted
Stage: 0

## Context

Every stage of this system will add something, or decide not to. Six months later, someone will find a component, or
the absence of one, and wonder why. Without the reason, they can only accept it blindly or change it blindly.

## Decision

We will keep architecture decision records in `adr/`, in Michael Nygard's format (title, status, context, decision,
consequences), with one addition: a "Revisit when" section for every decision that waits on a condition, and a
`Revisit-check` line that names the metric this system records for it, or says `manual:` when only a person can
judge it. A decision to not build something yet is recorded the same way, with status `deferred`. Numbering: ADR-00NN is stage NN's main decision; -A<k> marks another decision accepted at that stage, and -D<k> a deferral recorded at that stage.

## Consequences

Each record is short. A superseded or deferred record is kept, with its status changed, not deleted.
`tools/adr.py` lists the records, checks that each revisit condition names a metric the stage records, and evaluates
the conditions against a run.
