# ADR-0008: Bulk model work gets its own lane and token quota

Status: accepted
Stage: 8
Revisit-check: bulk_backlog_age_p95_min > 60 or chat_bulk_overlap_minutes == 0
Supersedes: ADR-0001-D1

## Context

Help-center imports call the same provider account as chat. The account's request and token limits are set per
organization and project, not per key, so a second API key doesn't add to them. A large import can use enough of
them that chat requests are rate limited.

## Decision

We will send all background model calls that use the interactive limits through the gateway with priority "bulk"
and a fixed share of them. Chat keeps the rest. Bulk work that exceeds its share waits in the queue. The nightly
ticket drafts go to the provider's batch API instead.

## Consequences

Large imports take longer, and the import page shows an honest estimate. Chat no longer competes with imports. The
share is a number with an owner. Workers wait on the gateway's limiter instead of retrying into 429s.

## Revisit when

Imports outgrow their share, so that the part nobody is watching should move to the batch API too; or chat and
imports stop overlapping in time.
