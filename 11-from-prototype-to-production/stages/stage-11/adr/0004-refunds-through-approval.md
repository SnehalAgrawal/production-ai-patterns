# ADR-0004: Refunds through a person's approval, with a key billing enforces

Status: accepted
Stage: 4

## Context

The product team wants duplicate charges refunded, not just explained. The system now has a side effect, and a
refund call that times out doesn't say whether the refund happened: "failed" and "succeeded" are joined by
"unknown" (Article #44).

## Decision

- The duplicate workflow ends with a pending approval, not an action. At most one open approval per charge.
- Every refund goes to a person (the automatic limit is $0 here, as in Articles #39 and #40). The reviewer sees the
  payments, the customer's own words and the exact action, and approves the action by its SHA-256.
- The decision is saved before anything acts on it. The refund carries the key `refund:<approval id>`, which billing
  enforces in the refund's own transaction.
- An unknown outcome is resumed by repeating the same refund with the same key. Nothing asks the model again.

## Consequences

Every approval is a person's time, and a queue where almost everything is approved can turn into a rubber stamp:
measure it like a component. An approval answered within the working day is a row with a status and a resume step.
