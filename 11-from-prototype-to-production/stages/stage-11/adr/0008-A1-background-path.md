# ADR-0008-A1: A background path for work that outlives a request

Status: accepted
Stage: 8

## Context

An import of 120 articles is 120 model calls of about ten seconds each. Inside the upload request, it ran into the
provider's per-minute limit: most articles failed, and chat turns in the same minutes were degraded. Nothing
recorded how far the import got.

## Decision

- An import is a job: a row with its progress, and one message per article in a queue in the shared store.
- Workers lease messages for 60 s (sized from the slowest normal article, about ten seconds, with room to spare),
  complete them with the lease token, retry failures after a backoff, and dead-letter a message after 3 attempts.
  GET /admin/imports/{id} shows progress and dead letters; someone has to watch them.
- Delivery is at least once. The index takes an article by its id, so a second delivery replaces rather than adds.

## Consequences

A worker is a second deployable to run. A duplicate delivery is still a paid model call. The queue deferral
(ADR-0001-D1) is superseded; its condition, a request running longer than 60 s, is not what showed the pressure:
the upload failed fast instead of running long.
