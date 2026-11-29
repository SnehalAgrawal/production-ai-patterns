# ADR-0011: An audit record per decision, apart from traces and from personal content

Status: accepted
Stage: 11

## Context

A consumer lender wants the assistant to propose actions its staff approve. Its compliance team asks whether, for
any decision, the system can show what the customer asked, what information was used, which model and instructions
produced the recommendation, who approved it and on what basis, months later. The traces can't: their content
expires after 30 days, and they would hold personal content that must be deletable.

## Decision

- An append-only, hash-chained audit log, one set of entries per decision: the offer (the question by SHA-256, the
  records used, the release, prompts and models, the action and evidence by SHA-256), the decision (approver, basis),
  and the outcome (with billing's refund id). It holds no message text.
- Decisions are reconstructed from these entries, never re-run: no model is asked.
- Erasure deletes a user's stored messages and redacts their words in approval evidence; the audit log stays complete.
- Residency per tenant, and deletion from backups, are documented, not built; whether a law applies is a question for
  legal and compliance teams (Article #41).

## Consequences

Records that must last as long as the rules require, and no longer. A stricter change process for everything in the
release manifest. Verification detects an altered entry, but anyone who can rewrite the whole chain can forge it: a
real system anchors the chain outside the database.
