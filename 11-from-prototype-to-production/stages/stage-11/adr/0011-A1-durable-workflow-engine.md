# ADR-0011-A1: A durable workflow engine for approvals that wait days

Status: accepted
Stage: 11
Supersedes: ADR-0004-D1

## Context

The lender's approvals can wait for days, across deploys, with reminders and deadlines. ADR-0004-D1's condition
(approvals waiting longer than 8 hours at the 95th percentile) is met.

## Decision

Long approvals move to a durable workflow engine: the wait is a durable timer and a signal, with model calls as
activities. This demo doesn't build one; Article #47's demo runs that design on a real Temporal server, including a
worker killed during a 24-hour timer.

## Consequences

Workflow code must be deterministic, and changing it needs workflow versioning (Article #47).
