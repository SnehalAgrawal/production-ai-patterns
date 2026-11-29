# ADR-0009-D1: Not yet: a separate deployment per tenant

Status: deferred
Stage: 9
Revisit-check: manual: a contract or a regulation requires a tenant's data or processing to be kept apart
Guards: none

## Context

Two tenants share one deployment, one store and one provider account, with the tenant enforced in the application
and in the data layer. Article #50: pool by default, silo for a reason.

## Decision

One pooled deployment for every tenant.

## Consequences

One thing to run and upgrade. A tenant that must be kept apart can't be, yet.

## Revisit when

A contract or a regulation asks for a tenant's own deployment, region or provider account. Only a person can see
that, so the check is manual.
