# ADR-0003-D1: Not yet: more agents

Status: deferred
Stage: 3
Revisit-check: agent_handover_share_30d > 0.05
Guards: agents.py, manager.py

## Context

One agent loop with two tools handles the open billing questions. Article #25 measured a manager design making 3.7
times as many model calls as a single agent and succeeding a third as often.

## Decision

One agent loop; no manager, no specialist agents.

## Consequences

Questions that need a capability the one agent doesn't have are handed to a person.

## Revisit when

More than 5% of agent-loop runs end with a handover, and reading them shows a capability one agent can't have.
