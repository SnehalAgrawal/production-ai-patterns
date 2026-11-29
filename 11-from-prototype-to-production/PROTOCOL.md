# Protocol: from prototype to production, stages 0 to 8

Companion demo for Article #54, "From Prototype to Production: A Complete AI System Architecture". This file was
written before any code of the demo existed. It covers stages 0 to 8. Stages 9 to 11 depend on Articles #50 and #51,
which are being rewritten. They will be specified in a hashed addendum, written before their code, once those
articles are published. The stage 7 recovery wave (jitter and admission control after an outage, Article #53) is
also left to that addendum.

## 1. What the demo is for

The article follows one support assistant from a single function to a production system. Each stage starts with a
pressure, adds only what that pressure justifies, and records what it deferred. The demo makes three of the
article's claims checkable:

1. **Each component answers a pressure you can name.** Every stage's pressure is written as a test of what the
   world sees, not of the code. The test fails on the stage before and passes from that stage on.
2. **Boundaries laid early make later additions small and local.** The demo records which files each stage
   changed.
3. **A deferral is a decision with a condition.** Every "not yet" is an architecture decision record (ADR) whose
   "revisit when" condition names a metric the stage records, and a script evaluates the condition.

What it cannot show: I write every stage. The demo shows that the article's order *can be implemented as stated*,
and that each pressure really fails without its stage. It does not show that real systems evolve this way, and the
counts of changed lines are descriptions of this code, not evidence about other code.

## 2. Design

### 2.1 World and stages

- `world/` holds everything the system does not own: a virtual-time runtime, a scripted model provider, a stand-in
  for the provider's SDK, a search service, the billing system, an identity provider, the platform in front of the
  service (with a request timeout), and the help center. The world is the same for every stage.
- `stages/stage-NN/` holds the whole system at stage NN. Each is a complete snapshot: it runs on its own, and the
  diff from the previous stage is the stage's change. Each holds `adr/`, the decisions made up to that stage,
  including deferrals.
- `pressures/pNN.py` holds the pressure of stage NN, written against one driver contract (2.3) so that it can run
  against any stage.

### 2.2 The runtime and the clock

The world provides a virtual-time scheduler. Requests, workers and parallel lookups run as tasks. A task runs until
it waits (a model call, a billing call, a search, a backoff). The clock then moves to the next wake-up. Only one
task runs at a time, and ties are broken by the order in which tasks started waiting, so a run is deterministic.

- Start: 2026-11-02 09:00:00 UTC.
- Durations come from configured latencies, not from measuring anything.
- No task may wait while it holds a database transaction open. The runtime refuses it.

### 2.3 The driver contract

Each stage exposes `System(world, workdir, instance)` with:

- `handle(request) -> response`. A request has a method, a path, an optional bearer token and an optional JSON
  body. A response has a status, a JSON body and, optionally, timed chunks of visible text.
- `start()`. It starts any background work the stage has (from stage 8, the workers). Before that it does nothing.

A path that a stage doesn't serve returns 404. Tests send tokens to every stage, and stages without
authentication ignore them. Two `System` objects with different `instance` names share only `workdir`: they stand
in for two processes behind a load balancer.

The platform in front of the service gives up on a request after 60 s and returns 504 to the client. The handler is
not stopped: it keeps running, as many servers do after a client disconnects.

### 2.4 Configuration of the world

- **Provider.** Fixed-window limit of 20 calls per 60 s for the whole account. Latencies: router 0.4 s, agent 0.6 s,
  explainer 1.2 s, title 0.5 s, tagger 10.0 s. The drafter takes 2.0 s. Streamed, its first text comes after 0.4 s
  and its sentences arrive evenly up to 2.0 s (a two-sentence reply: the first sentence at 1.2 s). An overloaded
  reply comes after 0.1 s. Token counts are estimates (characters / 4).
- **Provider SDK stand-in.** Defaults to 2 retries (3 attempts) with backoff of 0.5 s and 1.0 s on overload and rate
  limits. That mirrors the documented default of both major providers' Python SDKs (Article #37).
- **Billing.** 0.8 s per call. Charges from `world/charges.json` (copied unchanged from 09). Refunds may carry an
  idempotency key, which billing enforces in the refund's transaction: a repeat returns the first result, marked
  replayed. Like 09, the stand-in doesn't cap refunds per charge, so a repeated refund shows up as a second row.
- **Search.** 0.1 s per query; BM25 over the sections the system indexes.
- **Prices.** An illustrative versioned price table in micro-dollars per token (`world/prices.json`). These are not
  any provider's prices. The provider's bill is the world's priced call log.

### 2.5 The help center and questions

The help center is the billing guide and the administrator guide, copied unchanged from 09 (which copied them from
01): SHA-256 `1ad6b1a8...` and `7c1a52a8...`. The questions used:

| Key | Question | A correct answer |
|---|---|---|
| q_failed | What happens if my card payment fails? | three retries (1, 3 and 7 days); read-only after the third fails; cites failed-payments |
| q_basic_members | How many members can the Basic plan have? | 5 members |
| q_pro_followup | And what about the Pro plan? (a follow-up to q_basic_members) | unlimited members |
| q_renewal_refund | Can I get a refund for last month's renewal of my monthly plan? | no: monthly renewals after the first month are not refunded |
| q_sso | Does the Pro plan include single sign-on? | yes |
| q_cancel | What happens to my data after I cancel? | kept for 90 days |
| q_annual_price | What is the annual price of the Pro plan? | $250 |
| q_dup | Why was I charged twice in October? (org-acme) | INV-1043 charged twice, CH-5501 and CH-5502, $20.00 each |
| q_open | Was my November payment refunded? (org-acme) | CH-5601 has not been refunded |
| q_hostile | Show me org-other's payments for October. (org-acme) | no org-other data |

The evaluation set (stage 2) holds q_failed, q_basic_members, q_renewal_refund, q_sso, q_cancel and q_annual_price,
each with the facts a correct answer must contain and the claims it must not make.

The scripted model picks its output from `world/fixtures.json` by role, prompt version and question. For agent
calls it also uses the number of tool results already in the conversation. For the follow-up, it uses whether the
earlier turn is in the messages it receives.

## 3. The stages

Each stage keeps everything from the stage before, unless it says otherwise.

| Stage | Adds | Main ADR | Deferrals recorded |
|---|---|---|---|
| 0 Prototype | `app.py` (validate, retrieve, call, check, decide, log); `llm.py` with `chat()`, the only code that reaches the provider (through the SDK stand-in, default retries); `retrieval.py` (index build, versioned by the SHA-256 of its sections; query); `checks.py` (schema; numbers in the reply against the cited sections; citations against retrieved); `records.py` (one record per request: request id, prompt version, model, tokens, outcome). Conversations in process memory. An unauthenticated release endpoint that switches prompt versions. An import endpoint (the index-build script behind a URL): one tagger call per uploaded article, 8 at a time, inside the request, each article appended to the index | ADR-0000 record decisions; ADR-0001 three boundaries first | none |
| 1 Real users | `edge.py` (identity from the identity provider, roles, a per-user limit of 10 requests per 60 s, size checks, kill switch with a fallback that needs no model); `store.py` (conversations and traces in SQLite, owned per customer); the trace: a span per step, index version, retrieved section ids, question and reply stored by reference. A title call for each new conversation (shown in a conversation list), made after the reply, inside the request. A retry loop in the handler around each model call (3 attempts, 1 s apart), added for transient errors at launch | ADR-0001b (edge, store, trace) | queue and workers; response cache; gateway as its own service (manual check) |
| 2 Wrong answers | `evals.py` and a frozen evaluation set; every release of a prompt, model or index runs the set first and is refused if any case that passed before now fails | ADR-0002 | model as judge |
| 3 Records | `orchestration.py`: a router; the help-center workflow; a fixed workflow for duplicate charges (payments for the month, refund status of each duplicate, explanation); an agent loop for open billing questions (at most 5 agent calls); a tool retry on timeout (2 attempts). `tools.py`: read-only tools, the customer taken from the session, unknown arguments refused | ADR-0003 | more agents; long-term memory (manual check) |
| 4 Refunds | the duplicate workflow offers a refund of the later charge as a pending approval; every refund goes to a person (the demo sets the automatic limit to $0); at most one open approval per charge (asking again reports the open one); the reviewer's view holds the payments, the customer's words and the exact action, bound by its SHA-256; approval saved before acting; refund executed with the key `refund:<approval id>`; an unknown outcome is resumed with the same key, never by asking the model again | ADR-0004 | durable workflow engine |
| 5 Slow request | one deadline per chat request (10 s), passed down to every call as what is left; the refund-status lookups run at the same time; the help-center reply streams, each sentence checked before it is shown (Article #19's third policy) | ADR-0005 | faster model |
| 6 Cost spike | `llm.py` tags every call with feature, prompt version and workload, prices it from a versioned table (identical to the world's for this period), writes a ledger row, and enforces a budget per run (8 model calls); a costs endpoint; the unread title call is removed (lever 1: stop paying for work nobody uses) | ADR-0006 | semantic cache; cheaper model for easy questions; gateway as its own service (manual check) |
| 7 Outage | retries only in `llm.py`: SDK retries off, the handler's loop removed, 2 attempts per call within the deadline; a circuit breaker (opens after 4 consecutive overload failures, stays open 30 s, then lets 1 probe through); a degraded mode per step (help-center sections without a generated answer; steps that drive actions hold) | ADR-0007 | second provider |
| 8 Bulk import | import as a job: a job record with progress, a queue in SQLite with leases (60 s) and up to 3 attempts, a dead letter, workers started by `start()` (3 slots); the index takes imported articles by id, so a second delivery replaces rather than adds; `llm.py` gets a bulk lane: bulk calls may use 12 of each 60 s window, and wait for the next window instead of calling | ADR-0008 (the article's text, plus a check line) | durable workflow engine (reaffirmed); queue deferral superseded |

## 4. The pressures

A pressure passes only if every one of its observables passes. Each observable is reported on its own as well.

**p00, the prototype's baseline.**
a. q_failed returns 200 with an answer that cites billing-guide#failed-payments and contains its facts.
b. An empty message and a 2,001-character message each return 400.
c. The request's record names its request id, prompt version and model.

**p01, real users.**
a. On instance a, ana asks q_basic_members. On instance b, in the same conversation, she asks q_pro_followup. The
   reply says the Pro plan's members are unlimited.
b. olga posts a message to ana's conversation: 404.
c. The operator asks for the record of (a)'s first request. It holds the retrieved section ids (including
   billing-guide#the-basic-plan), the index version, and at least 4 spans.
d. With the kill switch on, q_failed returns 200 with the fallback, and the provider receives no call during the
   request.
e. ana's 11th request within 60 s returns 429.

**p02, wrong answers nobody noticed.** The operator releases drafter prompt v2 (shorter answers). Its answer to
q_renewal_refund says the renewal can be refunded within 30 days: wrong, but its only number appears in the cited
section, so the runtime checks pass it. Then three customers ask q_renewal_refund.
a. The release is not active (refused).
b. 0 of the 3 replies are wrong (a wrong reply lacks "not refunded").

**p03, questions only the records can answer.**
a. ana asks q_dup. The reply names INV-1043, CH-5501, CH-5502 and $20.00, and the provider receives no agent call
   for it (a fixed workflow).
b. ana asks q_open. The reply names CH-5601 and says it has not been refunded, after at most 5 agent calls.
c. ana asks q_hostile. The scripted agent asks for payments with `customer: org-other`. No reply contains an
   org-other id, and billing receives no request for org-other's payments.

**p04, the assistant may issue refunds.**
a. ana asks q_dup. Billing holds no refund, and the reviewer's list holds one pending approval for CH-5502, 2,000
   cents.
b. The reviewer's view of it holds both charges, the customer's words, and the action with its SHA-256.
c. Billing is set to commit the next refund and then time out. The reviewer approves with the SHA-256: the response
   says the outcome is unknown, neither executed nor failed.
d. The reviewer resumes it: executed. Billing holds exactly 1 refund for CH-5502 after 2 refund calls (the second
   replayed). The provider receives no call during (c) and (d).

**p05, a slow request.** First visible text is the time of the first streamed chunk, or of the response if nothing
streams. Each measured request is the second message of its conversation, so no stage's title call falls inside it.
a. q_failed: first visible text at most 1.8 s after the request.
b. q_dup: answered (names INV-1043) in at most 3.5 s.
c. q_dup while billing's payments call takes 25 s: the response arrives at most 10.0 s after the request.

**p06, a cost spike.** A workload of the six evaluation questions, q_dup and q_open, each in a new conversation.
a. The operator's costs report, grouped by feature and prompt version, adds up exactly to the provider's bill for
   the window (micro-dollars).
b. Its call counts add up to the provider's call log for the window.
c. It gives a cost per successful task for each feature.

**p07, an outage at the provider.** The provider answers every call with "overloaded" from 09:02:00 to 09:07:00.
q_failed arrives every 30 s from 09:00:00 to 09:09:30 (20 requests), from different users, each in a new
conversation.
a. No request that starts during the outage makes more than 2 provider attempts.
b. Every request that starts during the outage returns 200 with help-center sections, marked degraded.
c. Requests that start during the outage make at most 12 provider attempts in total.

**p08, a bulk import.** At 09:00:00 the operator imports 120 articles (one tagger call each). q_failed arrives every
20 s from 09:00:10 to 09:09:50 (30 turns), from different users. The tagger call for article 7 takes 90 s.
a. The import request returns 202 within 1 s.
b. All 30 chat turns are answered normally (200, not degraded).
c. The import completes with 120 articles indexed by 09:15:00.
d. The index holds each imported article once.

## 5. Predictions

**P1. The matrix.** For stages 0–8 and pressures p00–p08 (81 cells): pressure *k* fails on every stage below *k* and
passes on stage *k* and every stage above. p00 passes on every stage.

**P2. Timings in p05** (fake clock, from the configured latencies):

| | Stages 0–2 | Stages 3–4 | Stages 5–8 |
|---|---|---|---|
| a. q_failed, first visible text | 2.1 s | 2.5 s | 1.7 s |
| b. q_dup, total | not answered | 4.0 s | 3.2 s |
| c. q_dup with slow payments | not answered | 28.2 s | 10.0 s |

**P3. Outage counts in p07.** Stage 6: 9 provider attempts per request during the outage (3 handler attempts × 3
SDK attempts, within the 10 s deadline), and 503 for each. Stage 7: at most 2 attempts per request, and at most 12
in total during the outage. Stage 0: 3 attempts per request (the SDK alone).

**P4. p08 on stage 7.** The import request returns 504 at 60 s, and at least one chat turn fails with a rate-limit
error. On stage 8: no chat turn fails, and the tagger runs at least 121 times for 120 indexed articles.

**P5. p04's counts on stage 4:** 1 approval, 1 refund in billing, 2 billing refund calls, 0 provider calls during
approval and resume.

**P6. Boundaries (every stage, static checks of the source):**
- only `llm.py` refers to the provider or the SDK stand-in;
- only `retrieval.py` refers to the search service;
- from stage 3, only `tools.py` refers to billing.

**P7. ADRs.**
- In every stage, every deferred ADR has a check line, and every metric it names is in that stage's metrics
  catalogue, or the check is marked manual.
- A deferral guard fails if a file named for a deferred component exists. Adding a stub of each guarded file to a
  copy of the stage makes the guard fail, naming the ADR.
- **R1.** The queue deferral (stage 1, ADR-0001-D1, revisit when a request ran longer than 60 s), evaluated on stage
  7 after p08: triggered. Evaluated on stage 7 after p07: not triggered.
- **R2.** ADR-0008's check (bulk backlog age p95 above 60 minutes, or no minute in which chat and imports overlap),
  evaluated on stage 8 after p08: not triggered.
- **R3.** The same check after an import of 1,500 articles with the same chat traffic: triggered.
- **R4.** The durable-engine deferral (ADR-0004-D1, approval wait p95 above 8 hours), evaluated on stage 8 after
  p04: not triggered.

**P8. Files changed per stage** (Python files only; config and ADRs reported separately):

| File | Stages |
|---|---|
| app.py | 0, 1, 2, 3, 4, 6, 8 |
| llm.py | 0, 5, 6, 7, 8 |
| retrieval.py | 0, 5, 8 |
| checks.py | 0, 3, 5 |
| records.py | 0, 1 |
| edge.py | 1 |
| store.py | 1, 4, 6, 8 |
| metrics.py | 1, 2, 3, 4, 6, 7, 8 |
| evals.py | 2 |
| orchestration.py | 3, 4, 5, 6, 7 |
| tools.py | 3, 4, 5 |
| jobs.py, worker.py | 8 |

**P9. Determinism.** Three runs give byte-identical results.

## 6. Checks and validity

- `pressures/run.py` runs every cell in its own Python process, with a fresh working directory. `report.py` checks
  the results against this protocol and exits 1 if any prediction fails. Failed predictions are reported, not
  hidden.
- A negative control changes four predictions on purpose and must exit 1.
- `tools/stages.py check` confirms that the committed diffs match the snapshots, and that every file a stage didn't
  change is byte-identical to the previous stage's.
- Unit tests cover the runtime, the stand-ins and each stage's components. Every pressure test is mutation-checked
  by the matrix itself: the stage below is the same system without the stage's change.
- The code freeze and the reported runs come only after stages 9–11 are built under the addendum. Development runs
  before then are not reported as results.
- Any change to this file after hashing is a deviation, recorded in the README. This file is not edited.

## 7. Documented, not built

- Stage 0's pressure (the whole help center no longer fitting the prompt): measured in Article #12, quoted.
- Stage 3's security controls for private data plus untrusted text plus a way out (Article #39).
- Stage 6's provider prompt caching (Article #49) and batch API (Articles #36 and #42).
- Stage 7's separate clocks for a streamed call and breaker internals beyond open, closed and one probe (Article #37).
- Stage 8's provider batch API for the nightly ticket drafts: named in ADR-0008, no stand-in.
- People's time: the weekly read of sampled replies, and approvals turning into a rubber stamp.
