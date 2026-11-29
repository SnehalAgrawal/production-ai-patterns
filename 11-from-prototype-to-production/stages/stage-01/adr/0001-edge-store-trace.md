# ADR-0001: An edge, state out of the process, and a trace per request

Status: accepted
Stage: 1

## Context

The assistant is in front of every customer, on several instances behind a load balancer. A conversation kept in one
instance's memory breaks when a follow-up lands on another. A customer could continue another customer's
conversation by its id. The first screenshot has arrived ("why did it say this?"), and the request record can find
the request but not explain the reply.

## Decision

- An edge takes identity from the identity provider, applies roles, a per-user limit and the size checks, and owns a
  kill switch whose fallback needs no model.
- Conversations, their turns and the traces live in a shared store. A conversation belongs to one customer; any
  other customer gets 404.
- Each chat request leaves a trace: a span per step, the index version, the retrieved section ids, the prompt
  version and model, and the question and reply by reference to stored content with a 30-day retention.

## Consequences

Storing conversations and traces creates copies of customer data. Retention is set now, in one place (the content
table), while there is one store to set it for. The edge and the store add a database to operate.
