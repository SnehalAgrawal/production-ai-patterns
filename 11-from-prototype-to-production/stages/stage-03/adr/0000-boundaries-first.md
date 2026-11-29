# ADR-0000: Lay three cheap boundaries before any pressure

Status: accepted
Stage: 0

## Context

The prototype is one handler: validate, retrieve, call, check, decide, log. Nothing is pressing on it yet. Some
choices are cheap now and expensive to retrofit: where model calls happen, where the reasons for a reply are
recorded, and (once tools exist) where tool calls are authorized.

## Decision

- Every model call goes through `llm.chat()`. No other code reaches the provider or its client library.
- Every request leaves one record with its request id, the prompt version and the model that produced the reply.
- When tools arrive, one module will authorize every tool call.

## Consequences

Later stages can add responsibilities to `chat()` (timeouts, attribution, retries, quotas) in one place, and a
screenshot of a reply can be traced to a request. The record is deliberately thin: it doesn't hold the question,
the reply or what retrieval returned.
