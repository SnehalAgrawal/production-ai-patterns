# ADR-0009: The tenant comes from identity and goes everywhere, with a second lock on data

Status: accepted
Stage: 9

## Context

The company now sells the assistant to other SaaS companies. "Can I get a refund for my August invoice?" means a
different help center, a different billing system, a different policy and a different bill depending on who asks.
User ids are unique only within a tenant.

## Decision

- The tenant comes from the verified identity, at the edge, never from a request field or from the model. It is
  attached to every conversation, trace, ledger row, approval, job and queue message, and every store query filters
  by it.
- Two locks on data. The application passes the tenant everywhere; and the data layer has nothing shared to fall
  back to: an index per tenant (Article #50 measured it as the only retrieval design without cross-tenant
  interference) and each tenant's own billing system, reached only through `tools.py`.
- Per-tenant knobs as declared data (`tenants.json`), not a forked prompt: the product name, and the retrieval score
  threshold, which depends on the size of each help center.
- Each tenant's interactive model calls are capped at 12 per minute in the gateway. A cap limits; it doesn't reserve:
  with the bulk lane busy too, the caps and the lane add up to more than the provider allows.
- The evaluation set is sliced by tenant, and a release that regresses any tenant is refused, naming it.

## Consequences

The tenant becomes part of every key and every test. Isolation is tested the way an attacker would, on every
release: a canary in globex's data must never reach acme.
