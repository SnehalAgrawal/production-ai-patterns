# ADR-0001-D3: Not yet: the model client as its own service

Status: deferred
Stage: 1
Revisit-check: manual: a second application needs to call models through this provider account
Guards: gateway_service.py

## Context

One application calls the model, through one function (ADR-0000).

## Decision

The model client stays a module in this service.

## Consequences

No extra deploy, network hop or on-call rotation. Turning it into a service later is a small job, because every
call already goes through one function.

## Revisit when

A second application needs to share the provider account. Only a person can see that, so the check is manual.
