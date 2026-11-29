# 11-from-prototype-to-production

Companion code for **[From Prototype to Production: A Complete AI System Architecture](https://snehalagrawal.com/articles/from-prototype-to-production-a-complete-ai-system-architecture/)** (Article #54).

> **Status: frozen, reported and reviewed.** Stages 0 to 8 were specified by `PROTOCOL.md`, 9 to 11
> by `PROTOCOL-ADDENDUM-1.md`, and stage 7's recovery wave (carried into 8 to 11) by `PROTOCOL-ADDENDUM-2.md`, each
> hashed before its code. The code was frozen on 2026-11-29 at 11:09:35 UTC (`results/freeze.json`, 467 files), and
> three runs followed.

The article follows the series' support assistant from one function to a production system, one pressure at a time,
and argues for an **order**: what to add when, what to leave for later, and how to write both down. This demo makes
three of its claims checkable:

1. **Each component answers a pressure you can name.** Each stage's pressure is a test of what the world sees. It
   fails on the stage before and passes from that stage on.
2. **Boundaries laid early keep later additions small and local.** The demo records which files each stage changed.
3. **A deferral is a decision with a condition.** Every "not yet" is an architecture decision record (ADR) whose
   "revisit when" condition names a metric the stage records, and a script evaluates it.

**What it can't show.** I wrote every stage. The demo shows that the article's order *can be implemented as stated*
and that each pressure really fails without its stage. It doesn't show that real systems evolve this way, and the
counts of changed lines describe this code, not other code.

It needs Python 3.10 or later and nothing else: no dependencies, no network, no model, no API key. Every run takes a
few seconds. It was developed on Python 3.12.13, SQLite 3.51.0, macOS 26.7.3.

## How it is built

```text
world/          everything the system doesn't own, the same for every stage: a virtual-time runtime, a scripted
                model provider, a stand-in for the provider's SDK, a search service, billing, an identity provider,
                the platform in front of the service (60 s request timeout), the help center
stages/         stage-00 ... stage-11: the whole system at each stage, each runnable on its own, with adr/
diffs/          00-01.diff ... 10-11.diff: each stage's change, generated from the snapshots
controls/       stage-07-before-recovery: stage 7 as built before the recovery wave, kept unchanged as a control
postfreeze/     diagnostics run after the freeze (their own hashed protocol), outside the frozen folders
pressures/      p00 ... p11: one test per pressure, run against any stage through one driver contract
tools/          stages.py (diffs, brackets), adr.py (records, guards, revisit conditions), fitness.py (boundaries)
tests/          unit tests for the world and for each stage's components
```

**World and stages are separate on purpose.** The pressures come from the world: customers, billing, finance, the
provider, an import. The tests look only at what the world can see (responses, the provider's own call log,
billing's own records, the search index, and what the system serves through its endpoints), so the same test runs
against every stage.

**Virtual time.** Requests, workers and parallel lookups are tasks on a deterministic scheduler. A task runs until it
waits (a model call, a billing call, a search, a backoff), and the clock then jumps to the next wake-up. Durations
are configured latencies, not measurements. Two `System` objects with different instance names share only their
working directory: they stand for two processes behind a load balancer.

### The stages

| Stage | Pressure | What it adds | Records |
|---|---|---|---|
| 0 Prototype | (baseline) | One handler: validate, retrieve, call, check, decide, log. `llm.chat()` is the only code that reaches the model; one record per request names the prompt version and model | ADR-0000, ADR-0000-A1 |
| 1 Real users | a follow-up on another instance; another customer's conversation; "why did it say this?" | edge (identity, roles, per-user limit, kill switch), a shared store, a trace per request. Also a handler retry and a title call, added where the code happened to be | ADR-0001; deferred: queue, response cache, gateway service |
| 2 Wrong answers | a prompt change makes an answer wrong while every runtime check passes | a frozen evaluation set gating every release | ADR-0002; deferred: model as judge |
| 3 Records | "Why was I charged twice in October?" | router, fixed workflow for duplicate charges, agent loop for open billing questions, read-only tools with the customer from the session | ADR-0003; deferred: more agents, long-term memory |
| 4 Refunds | refund the duplicate | pending approval, a person sees the evidence, decision saved before acting, a key billing enforces, resume on unknown | ADR-0004; deferred: durable workflow engine |
| 5 Slow request | first text, total wait, a slow dependency | one deadline passed down, parallel lookups, a streamed reply checked per sentence | ADR-0005; deferred: faster model |
| 6 Cost spike | explain the bill by feature and prompt version | attribution, pricing, a ledger and a run budget in `llm.chat()`; the unread title call removed | ADR-0006; deferred: semantic cache, cheaper-model routing |
| 7 Outage | the provider is overloaded for five minutes; when it recovers, thirty customers' apps retry | retries only in `llm.chat()`, a circuit breaker, degraded modes; then the recovery wave: the provider's Retry-After honoured by every instance, admission at the edge on a ramp after recovery, and jitter in when apps are told to come back | ADR-0007, ADR-0007-A1; deferred: second provider |
| 8 Bulk import | 120 articles while customers chat | jobs, a queue with leases and dead letters, workers, idempotent indexing, a bulk lane in the gateway; the release gate moved to the background | ADR-0008, ADR-0008-A1, ADR-0008-A2; queue deferral superseded |
| 9 Second tenant | globex buys the assistant: its own help center, billing, users (u_42 at both) | the tenant from identity on every row and query, an index per tenant, each tenant's billing behind `tools.py`, per-tenant knobs, a per-tenant interactive cap, evaluation sliced by tenant | ADR-0009; deferred: a deployment per tenant (manual) |
| 10 Model deprecation | medium-2026-06 retires on 2026-11-20 | a release manifest (prompts, models, tool schemas, code, indexes, evaluation set), the release id on every record, a canary per conversation, promotion, rollback by reference with a preflight | ADR-0010 |
| 11 Regulated customer | a decision explained 120 days later, after the customer's content was erased | a hash-chained audit record per decision, reconstruction without re-running, erasure | ADR-0011, ADR-0011-A1 (durable engine, accepted, not built); engine deferral superseded |

## Run it

```bash
python -m unittest discover -s tests          # unit tests (about a second)
python pressures/run.py --dev                  # every pressure against every stage, plus the revisit conditions
python pressures/report.py runs/<time>/results.json
python pressures/report.py runs/<time>/results.json --negative-control
python pressures/compare.py runs/<a> runs/<b>  # repeat runs: identical?
python tools/stages.py brackets                # which stages changed each file's code
python postfreeze/diagnostics.py               # the recovery wave, one part removed at a time
python tools/adr.py table 8                    # the deferrals at stage 8
python tools/adr.py check && python tools/adr.py mutate
python tools/fitness.py
```

`runs/` is not committed. `--dev` skips the freeze check; after the freeze, `run.py` refuses to run if any input changed.
A full run also runs p07 against `controls/stage-07-before-recovery/` and reports it separately from the matrix.

## Reported results

Three runs after the freeze (`runs/20261129T110958Z`, `…111020Z`, `…111043Z`, not committed) gave byte-identical
`results.json` (SHA-256 `a712334b7ad67f45f071337b229c196ca7982103ee79df55258753de23b7066c`) on Python 3.12.13,
SQLite 3.51.0, macOS 26.7.3.

- **The matrix is exactly lower-triangular:** each of p01 to p11 fails on every stage below its own and passes from
  its own stage on; p00 passes everywhere. No unhandled error in any cell or background task.
- **48 of 58 predictions held.** The 10 that failed, all reported:
  - P4 and R1: the stage 7 import returned 200 after 30 s with 17 of 120 articles. Rate-limited tagger calls failed
    at once, because the provider's reset came after the 30 s call timeout, so the import failed fast instead of
    reaching the platform's 60 s timeout, and the queue deferral's condition (a request over 60 s) didn't fire.
    P4's "a chat turn fails with a rate-limit error" can't be seen on stage 7 at all: stage 7 answers degraded
    instead (its two degraded turns are recorded as `(200, None)`).
  - P8, four rows: `app.py` also changed at stages 5 and 7, `orchestration.py` at 8, `records.py` at 3, and
    `tools.py` didn't change at 5.
  - P8, two rows (`edge.py`, `store.py`): the recovery wave changed them at stage 7, as `PROTOCOL-ADDENDUM-2.md` B6
    said before any code.
  - B2 and B4: the control (stage 7 before the recovery wave) was predicted to answer every waiting customer by
    10:15 and to drain no later than stage 7. It answered 13 of 30. This is stage 7's own doing, not the outage's:
    stages 0 to 6, whose stacked retries keep trying a refused call inside the request's deadline, answered all 30
    (the last 66.4 to 244.1 s after recovery, with 150 to 2,084 refusals). Stage 7 gives a turn up as soon as a call
    is refused, and with two calls a turn, the first calls of returning turns used up each minute.
- **The negative control** flips five predictions that held; the report finds all five failing.
- **The recovery wave, p07 parts d and e** (10:05 to 10:15, after a five-minute outage, thirty waiting customers):

| | Control (stage 7 before) | Stages 7 and 8 | Stages 9 to 11 |
|---|---|---|---|
| Provider rate-limit refusals after recovery | 984 | 4 | 0 |
| Customers answered normally by 10:15 | 13 of 30 | 30 | 30 |
| Last normal reply, after recovery | (not all answered) | 190.8 s | 310.3 s |
| Peak provider attempts in one second | 41 | 6 | 6 |
| Paid calls in turns that ended without a normal reply | 158 | 4 | 6 |

The last row is the router calls minus the drafter calls that succeeded; it means something only from stage 3, where
a turn has a router (on stages 0 to 2 it comes out negative). On stages 9 to 11 the provider refused nothing: each
tenant's cap (12 calls a minute) stays under the provider's 20, so what passes p07 there is the cap with D5's pause,
not the provider's pause.

- **Revisit conditions:** R1 not triggered (failed prediction, above); R1-control, R2 and R4 not triggered; R3
  triggered (118.7 min); R5 triggered (72 h).

## Post-freeze diagnostics: which part of the recovery wave does the work

The delegated review's ablations suggested that the ramp barely acts in p07. Its numbers came from a scratch copy, so
`postfreeze/PROTOCOL-POSTFREEZE.md` (hashed 2026-11-29 11:22:38 UTC, SHA-256
`d02cef2ee238d24e31e9ab9ce653440d0a5498f0982f6dfa274b0c9b545d4b75`) specified the runs that replace them, before
`postfreeze/diagnostics.py` was written. Each run changes one thing in a copy of stage 7 and runs the frozen p07; the
freeze still holds. These are diagnostics, not predictions. Two runs gave identical `postfreeze/results-1.json`.

| Stage 7 copy | p07 d / e | Refusals after recovery | Answered | Last normal reply |
|---|---|---|---|---|
| As frozen (reproduces the reported run) | pass / pass | 4 | 30 | 190.8 s |
| No ramp (it ends as soon as it starts) | pass / pass | 3 | 30 | 190.8 s |
| No jitter | fail / fail | 11 | 9 | (not all answered) |
| No shared pause | fail / fail | 116 | 29 | (not all answered) |
| Twelve other jitter seeds | 12 of 12 pass | 2 to 5 | 30 | 132.5 to 191.9 s |

In the as-frozen run, while a ramp was active, the edge admitted 31 turns, refused 26 for the pause and 1 for the
ramp. The pause and the jitter carry the result; the ramp, counted in turns per second against a limit of 20 calls a
minute, almost never binds.

## Delegated review

A separate Claude agent reviewed the frozen demo on a scratch copy, and another the article (checked by a second
model, not by a person). The demo review reproduced the reported results byte for byte and the negative control, and
found no defect that changes a reported number or verdict. Its findings, and what was done:

- The ramp's small part (above): measured after the freeze and stated in the article.
- The control's starvation is stage 7's own regression (above): explained here and in the article.
- Gaps left open, stated rather than fixed after the freeze:
  - From stage 9, the admin endpoints that act on the whole platform (the kill switch, releases, the audit chain's
    verification) check only the operator role, not the tenant: globex's operator can switch off acme's assistant.
    p09 checks traces and jobs, not these. A platform needs a role above the tenants' operators.
  - The breaker, the bulk lane and the tenant windows in `llm.py` are keyed by the world, so two `System` instances
    in this one interpreter share them, although the docstrings say "per process". No pressure from stage 7 on uses
    two instances, so no result depends on it; the pause and the ramp are in the shared store and are shared as
    designed.
  - On stages 9 to 11, a chat call takes a tenant slot before the breaker is checked, so a call the open breaker
    stops still uses a slot.
  - After erasure (stage 11), the approval evidence is redacted, so its recorded SHA-256 can no longer be recomputed
    from what is stored; the hash chain itself still verifies.
  - p10's results record `"accepted": true` under part a, because `p10.py` reuses the variable for part b; part a's
    verdict was computed before and is right (that release was refused, naming globex).
  - p10b checks the canary share only as "more than 0 and fewer than 20" of 20 new conversations (1 was observed at
    10%); p11a's "text not retained" would hold at day 120 from the 30-day retention alone, so p11c is the test of
    erasure.
- ADR-0008's file says the provider's limits are set "per organization and project", which is one provider's
  wording; the article's condensed copy says organization (and, at one provider, project).

The article review's corrections (claims scoped to the evidence, quotations that were paraphrases, titles instead of
article numbers) were applied to the article only.

## Deviations from PROTOCOL.md so far

`PROTOCOL.md` was hashed at 2026-11-29 08:51:02 UTC (SHA-256 `b2fa46aeda3ee5836fcca0370e307d2870cb7c604a8c28da51006916c6de9c0f`)
before any code. It is not edited; these are recorded instead.

- **D1, p01's follow-up question.** The protocol's pair (q_basic_members, then "And what about the Pro plan?")
  couldn't work: BM25 returned only the audit-log section above the 3.0 threshold for the follow-up, so the scripted
  answer's citation was never retrieved and the check declined it on every stage. The pair is now q_sso, then "Does
  the Basic plan have it too?", which needs the earlier turn just as much and retrieves the section its answer cites
  (billing-guide#the-basic-plan, score 5.69). p01c therefore expects billing-guide#the-pro-plan in the record of the
  q_sso request.
- **D2, ADR numbering.** ADR-00NN is stage NN's main decision, so that stage 8's is ADR-0008, as in the article.
  Stage 0's records are ADR-0000 and ADR-0000-A1 (the protocol's table said ADR-0001 and ADR-0000), and stage 1's is
  ADR-0001 (the protocol said ADR-0001b). The deferral names the protocol uses (ADR-0001-D1, ADR-0004-D1) are
  unchanged.
- **p02's timing, which the protocol didn't state.** The three customers ask in the minute after the release. On
  stage 3 in development, the release gate's evaluation run used the provider's whole 20-call minute, and questions in
  that minute got the fixed error, which p02's definition would have counted as wrong replies. The same-minute effect
  is recorded as a note in every p02 run (a second release attempt, then one question).
- **Fixture addition.** The help-center drafter's scripted answer for the three billing questions says the help
  center can't answer questions about the customer's own charges. Without it the scripted model raised "no script".

`PROTOCOL-ADDENDUM-1.md` was hashed at 2026-11-29 09:35:45 UTC (SHA-256
`1560d1246379ef165c972f4b2454a2e5ce80793656a911df6c029fe2ec38795e`) before any code of stages 9 to 11.

- **D3, stage 8's idle polling** (recorded in the addendum itself): idle workers back off from 1 s to 300 s, so the
  clock can move by weeks.
- **D4, the per-tenant interactive cap is 12 calls a minute, not the addendum's 8.** With 8, stage 9 would have failed
  p05 (its measured minute makes 12 acme calls). 12 is 60% of the provider's 20; it was chosen in development against
  p05's burst (exactly 12) and p09d (globex 12 plus acme 6 is 18, under 20).
- **A per-tenant retrieval threshold** (acme 3.0, globex 2.0). globex's three-section help center scores its refund
  section 2.53 for the August question, under the 3.0 tuned on acme's help center at stage 0.
- **p08 counts imported articles in every index**, since indexes are per tenant from stage 9.
- **Bugs found by building, fixed where they were introduced, before any freeze:**
  - Stage 6: the orchestrator kept the run's context on the shared object, so overlapping requests overwrote each
    other's (p09d crashed). It is per task now (stages 6 to 11).
  - Stage 2: the evaluator scored a run with no model answer as wrong. From stage 3 the gate's own calls ran past the
    provider's minute, and it reported spurious regressions (q_annual_price and q_cancel, next to the real
    q_renewal_refund). "Not evaluated" is now separate, and makes the gate refuse as incomplete (stages 2 to 11).
  - Stage 8: the release gate moved to the background (ADR-0008-A2). p02 and p09 wait for its outcome.
  - Stage 10: the first candidate's gate crashed on a model missing from the system's price table. A release naming an
    unpriced model is now refused. A background task that dies is now reported by the harness, instead of looking
    like a gate still running.
  - Stage 9: an approval without a tenant slipped past the one-open-approval index (SQLite treats NULLs as distinct);
    the tenant is now required.
  - Stage 10: the preflight asked the search service directly, outside `retrieval.py`; the boundary check caught it.
- **p11c doesn't test `secure_delete`.** This SQLite build defaults to `secure_delete = 2` (FAST), and a copy of stage
  11 without the pragma also passed p11c. It shows the text is gone from the file, not that the pragma removed it.

`PROTOCOL-ADDENDUM-2.md` was hashed at 2026-11-29 10:51:38 UTC (SHA-256
`eb624557e32a9c89f65c305f110e86624bc2c43dac8bd306f423496ce6122a6f`) before any code of the recovery wave.

- **D5, stages 9 to 11: a tenant's own share also pauses its turns.** The addendum's wave reacts to the provider's
  refusals. From stage 9 each tenant's interactive calls are capped below the provider's limit (12 of 20 a minute),
  so the provider never refused, the ramp ended within ten seconds, and in development no customer of the thirty got
  a normal reply by 10:15: in every minute the first calls of new turns took all twelve slots and the second calls
  were refused. On stages 9 to 11, a call the tenant's share refuses now pauses that tenant's chat turns (only that
  tenant's, so p09's other tenant is unaffected) until the share reopens. Stages 7 and 8, which have no tenant cap,
  are as the addendum specifies.
- **The client app sends each retry as a new conversation.** The addendum says the app "sends the same message
  again"; here it does so without the earlier conversation's id, so that a degraded turn stored in that conversation
  doesn't become history for the next attempt.
- **A bug found by building, fixed before any freeze:** the shared pause first ended 0.1 s after the provider's
  reset (the stand-in's Retry-After counts from when the call reached it, not from when the refusal came back), and
  on stage 7 the first customer asking exactly at the next minute in p02 got a degraded reply. The pause now counts
  from when the call was sent.

## Limits

- **The model is scripted**, the billing system, the search service and the identity provider are stand-ins, and
  every customer and charge is fictional (org-acme's INV-1043 charged twice, as in demos 06 and 09).
- **Prices are illustrative** (`world/prices.json`), not any provider's.
- **One process, simulated.** Concurrency is real interleaving on a virtual clock, but there is no network between
  components, and "processes" are instances in one interpreter.
- **The stand-ins have rules chosen for the demo**: fixed rate-limit windows, no refund cap per charge (as in 09),
  scripted outputs chosen by question and role.

## Relation to 09

09 (Article #43) built the same assistant on #43's component map and broke it on purpose to show who owns each
failure. This demo uses the same component names and the same fictional data, but it is not 09's code: 09 doesn't sit
at one stage (it has stage 7 and 8 pieces, a fallback model that stage 7 here defers, and none of stage 6's pricing).
The help-center documents and the charges are copied unchanged from 09 (SHA-256 `1ad6b1a8...`, `7c1a52a8...`,
`7221eb0b...`); billing is adapted from 09's `billing.py`, with the same rules, held in memory.
