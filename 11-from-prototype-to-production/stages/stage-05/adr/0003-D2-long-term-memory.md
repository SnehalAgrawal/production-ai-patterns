# ADR-0003-D2: Not yet: long-term memory

Status: deferred
Stage: 3
Revisit-check: manual: support finds answers that need a fact about the customer that no record holds
Guards: memory.py

## Context

Everything the assistant needs about a customer can be looked up in billing or the conversation. Article #26: remember
what can't be looked up; look up what can change.

## Decision

No memory of customers beyond the conversation store.

## Consequences

Nothing to keep correct, delete, or explain later.

## Revisit when

Support finds answers that needed a fact no record holds. Only reading conversations shows that, so the check is
manual.
