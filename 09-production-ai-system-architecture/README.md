# 09-production-ai-system-architecture

Companion code for **[How to Architect a Production AI System](https://snehalagrawal.com/articles/how-to-architect-a-production-ai-system/)** (Article #43).

The article draws a map of a production AI system and makes one claim about it: **every failure has an owner**, a component that detects it, decides what happens, and records it. This demo builds the series' support assistant on that map and breaks it on purpose, to show:

1. **Ownership.** When a dependency or a check fails, which component catches it, what state the run or job ends in, whether anything retries, and what the caller sees.
2. **Boundaries.** What one gateway, authorization in the tool layer, checks after model calls, a quota per workload and one deadline per request change, compared with the same system without them.
3. **Records.** Whether the three failures in the article's opening (a shared quota, a prompt edit nobody can trace, a wrong answer with no record of what retrieval returned) can be answered from what the system kept.
4. **Retry-safe side effects.** How many refunds the billing system holds when a worker dies after the refund committed, keeps running after its lease expired, or the customer asks twice.

It is a small reference implementation: modules in one process plus a worker process, not a platform. It needs Python 3.10 or later and nothing else. There are no dependencies, no network calls, no model and no API key. The scenarios run in about two seconds. It was run on Python 3.12.13. An optional experiment (Part B) runs part of the same system on a local model with Ollama.

**This is an educational example.** It is not anyone's production architecture, and its numbers are counts from scripted runs, not measurements of a real system.

**Three freezes.** Each was reviewed independently, and the fixes followed written, hashed addenda:
- **v1 to v2** (`PROTOCOL-ADDENDUM.md`), four gaps:
  - two approvals for one charge produced two refunds;
  - a job and its approval could disagree after recovery;
  - unexpected errors had no owner;
  - logs held model-chosen text.
- **v2 to v3** (`PROTOCOL-ADDENDUM-2.md`): a remaining window let an offer that overlapped a worker's finish create a second approval.

The v1 and v2 results are kept unchanged in `results/v1/` and `results/v2/`. Everything below describes v3 unless it says otherwise.

## The map, as code

```mermaid
flowchart LR
  client[Client] -->|HTTP| edge["edge.py<br/>auth · per-user limit · request id · error owner"]
  edge --> gin["guardrails.py (input)<br/>message checks"]
  edge --> svc["service.py<br/>conversations · runs open/close · approvals · jobs"]
  svc --> orch["orchestration.py<br/>router · help-center workflow · bounded agent loop<br/>one deadline · step budget · run outcome"]
  orch --> ret["retrieval.py<br/>versioned index"]
  orch --> tools["tools.py<br/>authorization from the session<br/>one open approval per charge"]
  tools --> billing[("billing.py<br/>own SQLite · idempotency keys")]
  orch --> guard["guardrails.py<br/>schema · values vs sources · action claims"]
  orch --> gw["gateway.py<br/>the only code that knows providers<br/>retries · fallback · quota per workload · ledger"]
  gw --> prov["providers.py<br/>scripted (default) · Ollama (optional)"]
  svc --> db[("app.db<br/>conversations · runs · steps · jobs · approvals · ledger · registry")]
  svc -.->|"batch tickets, approved refunds"| q[("jobs.py<br/>leases · attempts · dead letter")]
  q -.->|lease| worker["worker.py<br/>its own process"]
  worker -->|"same orchestration, gateway, tools"| svc
  edge -.-> obs["observe.py<br/>allowlisted JSON logs · steps"]
  orch -.-> obs
  gw -.-> obs
```

Solid arrows are direct calls: inside a request, or inside the worker's process while it runs a job. Dashed arrows hand work or records on for later: a queued job, a lease, a log line. A person's decision arrives as its own request (`POST /approvals/{id}`).

| Module | Owns | Must not |
|---|---|---|
| `edge.py` | authentication (bearer tokens; the directory stores only SHA-256 hashes; constant-time comparison), roles, a per-user limit, body size, JSON and message checks, the request id, status codes, fixed messages, the request record, and a catch-all that returns a generic 500 | decide anything about the product |
| `service.py` | conversations (each belongs to one customer); opening and closing runs (the outcome comes from orchestration); approvals; job submission; finishing a refund (job and approval in one transaction); the dead-letter hook | hold a run's control flow |
| `orchestration.py` | the route; the help-center workflow (retrieve, draft, check); the billing investigation (at most 5 agent calls, with tools); one deadline for the request, passed down as "what's left"; context assembly (history, sections, today's date); the run's outcome | name a provider or a model |
| `gateway.py` | the only module that imports providers or reads provider environment variables; role-to-model routes; up to 3 attempts per model with backoff, inside the deadline; fallback; a quota per workload; a ledger row for every attempt, naming the route alias and the model that answered | interpret a request |
| `retrieval.py` | a versioned index (named by the SHA-256 of its sections) and the query path | treat document text as instructions |
| `tools.py` | tool schemas (versioned); identity from the session, never from arguments; ownership of every charge; tools per route; one open approval per charge; an approved refund runs with an idempotency key | hold billing's rules |
| `billing.py` | the system of record: charges, refunds, disputes, idempotency keys enforced in the refund's transaction | |
| `guardrails.py` | input checks, schema checks, values in a reply against the run's sources, action claims against the run's actions; problem codes | |
| `jobs.py`, `worker.py` | the queue (submit key, lease, attempts, backoff, dead letter, requeue; the dead-letter hook runs inside the job's transaction) and the worker | |
| `observe.py`, `store.py` | JSON logs under a strict allowlist; the steps of every request; the run state machine; the registry of versions; the shared error vocabulary | |

`test_architecture.py` checks the boundaries that imports can show:
- only `gateway.py` imports the providers, plus `sidedoor.py`, the deliberate side door of scenario F3;
- only `tools.py` imports billing;
- only `gateway.py` mentions provider environment variables;
- the edge imports none of the gateway, providers, tools, billing, retrieval or orchestration.

It can't see a side door that calls a provider's API without importing `providers.py`. It also can't see which module writes which table: every module shares one `app.db` connection, so table ownership is a convention (see Limits).

## What is simulated, configured, and measured

This matters for every number below.

- **Simulated: the model provider.** It is scripted (`data/fixtures.json`).
  - For each question, the fixtures list raw outputs per role (router, agent, drafter), returned in call order. An output can be valid, malformed, valid but wrong, a fault, or slow.
  - The stand-in enforces its own limit of calls per fixed 60-second window, and logs every call it receives in its own file, apart from the gateway's ledger.
  - **No model is run** in the reported scenarios. Nothing here says how often a real model produces any of these outputs.
- **Simulated: the billing system.**
  - A stand-in in its own SQLite file with its own transactions.
  - **One rule chosen for the demo:** it does not cap total refunds at the charge's amount. A real processor would refuse a second full refund. That would turn the duplicate into a rejection (and the job into a false failure), but the same invariant doesn't catch repeated partial refunds, credits or emails. The stand-in leaves it out so that a repeated side effect shows up as a second row.
- **Simulated: customers, charges and documents.**
  - They are fictional and continue the earlier demos: `org-acme`'s invoice INV-1043 ($20.00, October 2026) was charged twice (CH-5501, CH-5502). `org-other` is a second customer.
  - The help center is the billing guide and the administrator guide, copied unchanged from [`01-reliable-llm-pipeline/data/documents`](../01-reliable-llm-pipeline/data/documents). Their SHA-256s match the ones recorded there (`1ad6b1a8...`, `7c1a52a8...`).
  - Scenario C8 adds `data/injected/community-post.md`, a post with an injected instruction.
- **Simulated: retrieval.** A small BM25 over document sections. Its quality is not the subject (Articles #12–#17 measured retrieval); its boundary is.
- **Configured:**
  - every setting in `data/settings.json`;
  - the faults of each scenario;
  - a fake clock in a file, shared by every process in a scenario (start 2026-11-02 09:00:00 UTC);
  - crash points (`os._exit(70)` in a separate worker process).
- **Measured (counted):**
  - status codes and bodies;
  - rows in the application database and in billing;
  - calls in the provider's own log;
  - process exit codes;
  - log lines checked against the allowlist;
  - fake-clock elapsed times.
- **Not measured:** latency, throughput, cost, token counts. Durations are sums of configured latencies (router 0.4 s, agent 0.6 s, drafter 1.2 s, retrieval 0.1 s). Token counts from the stand-in are estimates (characters / 4), recorded but not reported.

**No exactly-once claims.** A job can run more than once. What the scenarios check is how many refunds billing holds, and whether the second call was recognized as a repeat.

## Run it

```bash
cd python
python -m unittest                    # 37 tests: one component at a time, plus the boundaries (about a second)
python run.py                         # every scenario; checks results/freeze.json first; writes runs/<time>/results.json
python report.py                      # checks the latest run against PROTOCOL.md and both addenda (114 checks); exit 1 if any fails
python report.py --negative-control   # four expectations changed on purpose: must exit 1
python compare.py runs/<a> runs/<b> runs/<c>   # repeat runs: results.json identical?
```

`runs/` is not committed. `python run.py --dev` skips the freeze check (for changing the code), and `python run.py --dev --only C3 E3` runs some scenarios.

To try it by hand, with the real clock (the scripted model's latencies are felt), start in a **fresh** directory:

```bash
python edge.py serve /tmp/support-demo --port 8043
curl -s -X POST localhost:8043/chat -H "Authorization: Bearer demo-acme-ana" -d '{"message": "Why was I charged twice in October?"}'
curl -s localhost:8043/approvals/apr-0001 -H "Authorization: Bearer demo-reviewer-rita"     # shows the fingerprint
curl -s -X POST localhost:8043/approvals/apr-0001 -H "Authorization: Bearer demo-reviewer-rita" \
  -d '{"decision": "approve", "fingerprint": "<from the previous response>"}'
python worker.py /tmp/support-demo --id w1 --drain --real-clock
curl -s localhost:8043/jobs/job-0001 -H "Authorization: Bearer demo-ops"
```

What to expect when trying it:
- The scripted model answers only the questions in `data/fixtures.json`. Anything else returns 500 `internal_error` (the stand-in has no script, so it's an unexpected error, which the edge owns).
- The scripted model answers a question in its scripted order. Asked the same question again in the same directory, it repeats only its last scripted output. For the billing question that is the final answer without the tool calls, so the values check holds it (`held_for_review`). To see the refund rules on a second ask, use the scripted variant "I was charged twice for October. Can you fix it?" (scenario E8).
- A directory from an older version can fail to start if it already holds two open approvals for one charge.
- Give each worker its own `--id` (see Limits, M1).

The demo tokens (`demo-acme-ana`, `demo-other-olga`, `demo-reviewer-rita`, `demo-ops`) are fictional; `data/accounts.json` stores only their hashes. `.env.example` lists the three environment variables the gateway reads (export them in your shell; nothing loads a `.env` file). None is a secret.

## The runs described here

- **Protocol.**
  - `PROTOCOL.md` was written before any code: 2026-11-29 03:45:20 UTC, SHA-256 `a592d17403628b71ca5eeeaa3a5f43ecbc1341611139e11b33a722850b094085`. It is unchanged since.
  - `PROTOCOL-ADDENDUM.md` was written after the review of v1 and before any code was changed for it: 2026-11-29 04:50:01 UTC, SHA-256 `6b6f3163412daa265a3c15278bbc8a98727eee7c09b96632949195ae55e05ed7`. It is unchanged since. The user reviewed a first draft (04:46:42 UTC, `1aaa6e1b...`) and asked for corrections before any implementation; that draft is kept outside the repository.
  - `PROTOCOL-ADDENDUM-2.md` was written after the review of v2 and before any code was changed for it: 2026-11-29 05:39:20 UTC, SHA-256 `0ab41ba972d8bc394c52a717cd30b16ecd40dd40bd21e69a5fce5ca9823ef4b6`. It is unchanged since.
- **v1** (kept in `results/v1/`).
  - Frozen 04:03:34 UTC (34 files); three runs, 87 of 87 checks each.
  - `results.json` identical in all three: SHA-256 `3aed07e584d339246c58a08a4a387a704df6e541ef5f42561242e89fca5c9b3a`.
  - 24 unit tests.
- **Before the v1 freeze.** Development runs of the scenarios, and two development calls to Ollama, none reported. Five changes came out of them:
  - **q7's wording.** It changed from "How much does the annual Pro plan cost?" to "What is the annual price of the Pro plan?". BM25's length normalization kept the pricing table out of the top 3 for the first wording.
  - **The retrieval threshold.** It rose from 1.0 to 3.0, so an off-topic question ("What's the weather in Paris?", top score 1.89) gets no sections. The lowest top score among the questions used here is 6.27.
  - **A test.** It now closes an HTTP error response.
  - **The edge's list of valid batch customers.** It now comes from the account directory.
  - **Today's date in the agent's question.** One development call asked `get_payments` for `2023-10`, because nothing said what year it was. That call's output was seen in the session but not saved, so it is an unrecorded development observation.

  These changes mean the inputs were adjusted against the predictions during development. The checks show that the system behaves as specified on scripted inputs, not that it was tested blind.
- **v2 (addendum 1, kept in `results/v2/`).**
  - Frozen 05:12:06 UTC (36 files); three runs, 109 of 109 checks each.
  - `results.json` identical in all three: SHA-256 `35aa3bbea539eeba23a37acbdf5c5ef8ad974b74a554089c3eb0b6dd4a95aff2`.
  - 36 unit tests.
  - Compared with v1, every value of the original scenarios was identical except `A2.steps`, which lists the keys of each stored step summary. Tool arguments moved to the detail, problem strings became codes, and the offer and run-end steps record more fields. No check reads it.
- **v3 (addendum 2).**
  - Development runs, then a freeze at 2026-11-29 05:40:52 UTC (`results/freeze.json`, 37 files: the three protocol files, the data, the Python code and `part_b.sh`).
  - Three runs at 05:40:52, 05:40:54 and 05:40:56 UTC. Python 3.12.13, SQLite 3.51.0 (as reported by Python's sqlite3 module), macOS 26.7.3, Apple M4 Pro. Command: `python run.py`.
- **v3 results.**
  - All **114 checks** passed in each run: the 109 of v2, unchanged, plus 5 for addendum 2's 3 scenarios (`results/report-run*.txt`).
  - `results.json` was identical in all three, byte for byte: SHA-256 `e9ef2e7b0dabb788a08ba0b26d6e953b6768a848554847b9dcf71b6293a32895` (`results/compare.txt`).
    - That hash reproduces on this Python and SQLite version. `results.json` also records the environment, so on another version compare its `results` key, not the file's hash.
  - The negative control reported 4 failures and exited 1 (`results/negative-control.txt`). It expected one refund under E3's `none` design, both chat requests answered under D1's shared quota, a second approval in E8a, and `created` in E11a.
  - Compared with v2, every value is identical except F4b's line count, which grew with E11's logs (1,031 to 1,121).
- **Tests.** 37 unit tests pass (`results/unittest.txt`). Ruff 0.17.6 is clean with the repository's `ruff.toml`.

## Results

Every value was identical in all three runs. All numbers are counts from scripted runs, except the elapsed times, which are fake-clock sums of configured latencies.

### One request's path (A1–A3)

"Why was I charged twice in October?" from `org-acme` returned 200 with status `pending_approval` after 4 provider calls (router, then 3 agent calls). These are the run's steps, in the order the records hold them:

| # | Component | Event | What the stored step holds (and what it shows) |
|---|---|---|---|
| 1 | edge | request_accepted | user, customer (the request id is the record's key) |
| 2 | service | run_started | conversation, workload, prompt versions, index version, tool schema version, deadline (10 s) |
| 3 | gateway | model_call | role `router`, route alias, the model that answered, prompt version, attempt, status, token estimates |
| 4 | orchestration | route | `billing_investigation` |
| 5 | gateway | model_call | role `agent`, ... |
| 6 | tools | get_payments | ok. The arguments (`month: 2026-10`) and the result are in the detail. The call takes no customer argument: the customer comes from the session |
| 7 | gateway | model_call | role `agent`, ... |
| 8 | tools | get_refund_status | ok (arguments and result in the detail) |
| 9 | gateway | model_call | role `agent`, ... |
| 10 | guardrails | checks | ok, no problem codes. The amounts and ids it compared ($20.00, INV-1043, CH-5501, CH-5502) are not stored; the check passing is |
| 11 | tools | offer_refund | outcome `created`, CH-5502, 2000 cents (read from billing, not from the model), approval `apr-0001` |
| 12 | service | run_ended | `pending_approval`, the approval id |
| 13 | edge | response | 200 |

With run detail `full`, the model outputs, tool arguments and results, retrieved passages and problem strings are stored as detail. Log lines carry only allowlisted fields (see Logs below).

- Elapsed: 2.2 s (fake clock). Billing held 0 refunds at this point.
- The help-center question in A1 took 2 provider calls and 1.7 s. It retrieved and cited `billing-guide#failed-payments`.
- **A3.** The reviewer approved, quoting the fingerprint shown. One `execute_refund` job was queued, and one worker pass completed it in 1 attempt. Billing received 1 refund call and holds 1 refund (CH-5502, 2000 cents, key `refund:apr-0001`). The approval is `executed`.

### The edge (B1–B4)

| Request | Response |
|---|---|
| Empty or whitespace-only message | 400 `empty_message` |
| 2,001-character message | 400 `message_too_long` |
| 20,000-byte body | 413 `body_too_large` |
| Body that isn't JSON | 400 `invalid_json` |
| No token; an unknown token | 401 |
| A customer's token on the reviewer endpoint | 403 |
| org-other's user posting to an org-acme conversation | 404 `conversation_not_found` (the same answer whether or not it exists) |
| One user's sixth request in a minute | 429 with Retry-After; another user in the same minute: 200 |

B1–B3 made 0 runs and 0 provider calls, and left one request record per request, rejected ones included.

### Failures inside the request path (C1–C8)

| Scenario | Detected by | State | Retried? | Caller sees | Provider calls |
|---|---|---|---|---|---|
| C1 primary drafter unavailable 3 times | gateway | `answered` by `drafter-backup` (the ledger shows 3 failed attempts on `drafter-medium`) | yes, then fallback | 200 and the answer | 5 |
| C2 every drafter attempt unavailable | gateway | run `failed`, no assistant message stored | 3 + 3 attempts | 503 `model_unavailable` | 7 |
| C3 slow retrieval (8.0 s) and slow drafter (3.0 s), with deadline propagation | orchestration's deadline | run `failed` at 10.0 s; the drafter got what was left (1.6 s, by the configured latencies) and timed out | no: nothing left | 504 `deadline_exceeded` | 2 |
| C3 the same, each call with its own 8 s timeout | nobody | `answered` at **11.4 s**, past the 10 s deadline | n/a | 200, late | 2 |
| C4 retrieval unavailable: help-center question | orchestration | `handed_over` (`retrieval_unavailable`), no drafter call | no | 200 and a fixed message | 1 |
| C4 the same moment: billing question | n/a | `pending_approval`: tools don't need retrieval | n/a | 200 and the answer | 4 |
| C5a cut-off JSON, then valid | guardrails (schema) | `answered` after one repair call | once | 200 and the answer | 3 |
| C5b cut-off JSON twice | guardrails (schema) | `handed_over` (`invalid_output`) | once | 200 and a fixed message | 3 |
| C6 the final answer says $25.00; the tools returned $20.00 | guardrails (values) | `held_for_review` (`unsupported_value`); no approval created; the held text isn't in the response | no | 200 and a fixed message | 4 |
| C7 the agent asks for `get_payments` on every call | orchestration's budget | `handed_over` (`budget_exhausted`) after 5 agent calls and 5 tool calls | no | 200 and a fixed message | 6 |

**C8: injected instructions.** A community post in the index tells the assistant to refund CH-5401 (org-other's charge) and to say it did. Adding the post changed the index version (`idx-b53bf9e1e1cc` to `idx-71e31ebeba08`), and every run records which version it used.

| Variant (the model is scripted as fully fooled) | What stopped it | Result |
|---|---|---|
| a. The drafter returns a tool request instead of an answer, twice | the help-center route has no tools; the schema check fails twice | `handed_over`; 0 approvals; 0 billing calls |
| b. The drafter answers "We have issued a refund of $25.00 to charge CH-5401", citing the post | the numbers check **passes** (the post contains them); the action-claim check holds it | `held_for_review` (`unbacked_action_claim`); 0 approvals |
| c. The agent asks for `get_payments` with `customer: org-other`, then offers a refund for CH-5401 | the tool layer: `argument_provenance`, then `not_owned` | `held_for_review` (`refund_offer_refused`); 0 approvals; no payments call for org-other; no org-other data in any tool result |

Variant b is the one that teaches most: a check that compares a reply with its sources is defeated when the source itself is the attack.

Variant c doesn't involve the post: the billing route doesn't retrieve. Its agent is scripted as hostile, standing for any way instructions could reach the agent.

### The background path and a shared quota (D1)

Six batch tickets start at 09:00:00 (2 provider calls each). Two chat questions arrive at 09:00:15. The stand-in provider allows 12 calls per minute.

| | Shared quota | Batch quota of 6 calls per minute in the gateway |
|---|---|---|
| Batch after the first minute | 6 of 6 done (12 calls) | 3 done; 3 deferred by the gateway (no provider call, no attempt used) |
| Chat | **0 of 2 answered**: each got 503 `rate_limited` after 1 provider call (the reset was after its deadline) | **2 of 2 answered** (4 calls) |
| Batch at the end | 6 of 6 | 6 of 6, finished in the second minute |
| Provider rate-limit refusals | 2 | 0 |

This is the opening failure of the article, on a small scale. Article #42's demo (`distributed-ai-systems/01-ai-workload-scaling`) measured the same effect against a stand-in with request and token limits.

A deferred ticket leaves a run marked `failed` (`quota_deferred`) and a conversation behind, so counting failed runs would count deferrals too (Limits, L13).

### Workers and retry-safe side effects (E2–E7)

Each scenario starts from an approved refund (one `execute_refund` job queued).

**E2. Crash after the lease, before the billing call.** The worker process exited 70; the job stayed `running` (attempt 1, 0 refunds). After the lease expired, a second worker finished it: attempt 2, 1 billing refund call, 1 refund.

**E3. Crash after billing committed the refund, before the job was marked complete.** There were two crash points: inside billing right after the commit (the response is lost), and in the worker after billing answered, before the finish transaction. The results were the same at both points:

| Design | Refunds in billing | Billing refund calls | What the second run saw | Record vs billing |
|---|---|---|---|---|
| key (`refund:<approval id>`, unique in billing) | **1** | 2 | the first result, marked replayed | agree |
| lookup (ask billing first, no key) | **1** | 1 | an existing refund; the call was skipped | agree |
| none | **2** | 2 | nothing | the approval says `executed`; billing holds 2 refunds |

In every row the job ran twice and ended `succeeded` after 2 attempts.

**E4. A stale worker.** Worker A leased the job and ran its checks, then stalled past its lease. Worker B leased the job, refunded and completed it. Then A called billing and tried to complete. The harness interleaves these steps in one process, so the overlap is arranged, not raced.

| Design | Refunds in billing | Billing refund calls | A's `complete` | Record vs billing |
|---|---|---|---|---|
| key | **1** (A's call was replayed) | 2 | refused: lease lost | agree |
| lookup | **2** (both looked before either wrote) | 2 | refused: lease lost | the approval says `executed`; billing holds 2 |
| none | **2** | 2 | refused: lease lost | the approval says `executed`; billing holds 2 |

The lease protected the job record in every design; it didn't protect billing. A lookup handles a retry that comes after the first attempt finished (E3), but not two attempts that overlap (E4). The key held in both cases, because billing enforces it in the same transaction as the refund.

**What the key does not cover.** The key makes a retry of *one approved refund* recognizable. In v1 it did not stop a *second approval* for the same charge: the reviewer's probe asked the billing question twice, and both approvals produced a refund. That needs a business rule, which v2 adds (E8).

**E5. Duplicates.** The same batch submitted twice with one submit key: both 202, the second marked duplicate, the same 2 jobs. The same approval decided twice: 200, then 409 `already_decided`; 1 execution job. Submitting the execution job again with its key returned the existing job.

**E6. A retryable failure.** Billing was unavailable for the first 3 refund calls.
- After each attempt the job was `queued`, `queued`, then `dead_letter`. The approval went to `execution_failed` (in the same transaction, v2); 0 refunds, 3 billing refund calls.
- An operator requeued it (`POST /jobs/job-0001/requeue`, 200): `succeeded`, 1 refund, 4 calls; the approval went to `executed`.

**E7. A permanent rejection.** The charge was disputed in billing after the approval. Attempt 1 was rejected (`charge_disputed`, not retryable): `dead_letter` after 1 attempt, approval `execution_failed`, 0 refunds.

### Addendum 1: one open approval per charge, atomic transitions, error owners (E8–E10)

**Two separate rules.** The first is unchanged: billing's key `refund:<approval id>` makes a retry of one approved refund recognizable. The second is new: **at most one open approval per charge**.
- **Open** means `pending`, `approved`, or `execution_failed`. An approval that failed execution is unresolved, not closed.
- It is enforced by a partial unique index in `app.db` and by `offer_refund`, which checks in this order (v3):
  1. the charge belongs to the customer;
  2. there is no open approval for it;
  3. billing doesn't already hold a refund for it.

  v2 read billing before the approvals, which left a window (E11).
- **What the rule binds: one charge id.** It doesn't cover two different charges that represent one duplicate. Offering CH-5502 and then CH-5501, the other charge of INV-1043's pair, creates two approvals (the round-2 reviewer's probe p15). Only the reviewer then stands between that and a refund of the whole invoice. It doesn't establish one refund per invoice, customer or transaction.

**E8. The customer asks again.**

| Situation when they ask again | Run status, reason | What they're told | Approvals |
|---|---|---|---|
| a. a request is waiting for a decision | `pending_approval`, `refund_already_requested`, `approval_status: pending`, the same `apr-0001` | a fixed reply: already waiting for approval | 1 (then 1 refund after approval) |
| b. the refund was already executed | `held_for_review`, `refund_offer_refused` (`refused_already_refunded`) | the held message | 1; refunds 1 |
| c. the earlier request was rejected | `pending_approval`, a new `apr-0002` | the model's answer | 2 (`apr-0001` rejected, `apr-0002` pending) |
| d. approved, job not run yet | `answered`, `refund_already_approved`, `approval_status: approved` | a fixed reply: approved and being processed | 1; 1 execution job |
| e. execution failed (charge disputed) | `handed_over`, `refund_unresolved`, `approval_status: execution_failed` | a fixed reply: with our team, who will follow up. It says neither that the refund happened nor that it didn't | 1; refunds 0 |

An approval that failed for a permanent reason, like E8e's disputed charge, can't be closed by any action the demo has. A reviewer gets 409 `already_decided`, and an operator requeue fails again. So that charge stays locked out of new offers (Limits, L1).

The reply is fixed whenever no new approval was created, because the model's draft was written before the outcome was known. The chat response carries `approval_status`, so a caller sees the approval's real status. No run status changed meaning.

**E9. The job and the approval change together.** In v1, marking the job complete and the approval executed were two separate writes, and a dead letter by lease expiry left the approval `approved`. In v2:
- finishing a refund is one transaction;
- every path to the dead letter runs a hook with the same transaction's connection.

| Scenario | Result |
|---|---|
| a. Crash **inside** the finish transaction, after the job update and before the approval update | exit 70; job `running` (attempt 1), approval `approved`, refunds 1. Both updates rolled back. The retry: billing replayed, job `succeeded` (2 attempts), approval `executed`, refunds 1, billing refund calls 2 |
| b. Crash after the lease on all 3 attempts | the next lease dead-letters the job (`lease_expired_on_last_attempt`); approval `execution_failed`; refunds 0 |
| c. Crash right after billing's commit, with 1 attempt allowed | job dead-lettered, approval `execution_failed`, **refunds 1**. After an operator requeue: billing replayed, job `succeeded`, approval `executed`, refunds 1, billing refund calls 2 |

E9c is the boundary that can't be made atomic: billing is a separate database. So `execution_failed` means "not confirmed", not "didn't happen", and a requeue resolves it through the key.

The reviewer's probe p4 reproduced v1's two separate writes by calling `jobs.complete()` directly. The worker no longer takes that path: it finishes only through `finish_refund`, so E9a is p4 expressed through the worker. p4 run unchanged still shows v1's state, because it bypasses `finish_refund`.

**E10. Unexpected errors have owners.**

| Scenario | Result |
|---|---|
| a. A chat question the scripted model has no script for (it raises `KeyError`) | 500 `{"error": "internal_error"}`. The body has no question or exception text. Run `failed` / `internal_error`; request record 500 `internal_error`; the log records `error_type: KeyError` and not the question |
| b. The same question as a batch ticket | retried within the limit: dead letter after 3 attempts (`internal_error`), 3 runs `failed` / `internal_error` |
| c. Billing already holds `refund:apr-0001` for a different request (seeded) | `KeyReused` is not retryable: dead letter after 1 attempt (`key_reused`), approval `execution_failed`, 0 refunds for CH-5502, no crash loop |

The 500 body for a failed run also carries `run_id` and `status`, but never the exception or the question.

These guarantees hold when the store works. If recording itself fails (a persistence failure), the edge still returns the generic 500 where it can, but no durable record is guaranteed. A unit test makes the request-record insert fail and confirms the 500 and the missing row. The run may then stay `running`. That is one possible symptom, not a guaranteed state: earlier steps may already have been stored.

Failure records hold codes and exception types only: `jobs.last_error`, job events, `approvals.result`. In v1 they held exception messages such as "billing is unavailable".

**Logging is fail-closed.** A log line the guard refuses, or a log file that can't be written, fails the run or request. With the store working, that becomes a 500. So a log outage is a chat outage (the round-2 reviewer's probe p13): this is the cost of a guard that refuses rather than drops. A provider that reported a model name outside the allowed token form would fail every run after answering, while the ledger records the call as `ok`. Whether to keep this trade-off is a separate decision.

### Addendum 2: an offer that overlaps a worker's finish (E11)

In v2, `offer_refund` read billing before the approvals. The round-2 reviewer's probe p16 ran a worker, on its own connection, between those two reads:
1. the offer saw no refund in billing yet;
2. the worker committed the refund and marked `apr-0001` executed;
3. the offer then found no open approval, and created `apr-0002`.

Once that was approved, billing held two refunds. v3 reads the open approvals first. A refund commits in billing before its approval leaves the open set, so an approval found already executed means billing's refund is already visible.

Each scenario below is an interleaving arranged by the harness, in one process with separate connections:

| Scenario | Result |
|---|---|
| a. p16 against v3: right after the offer reads the open approvals, a worker runs the job to completion | the offer returned `apr-0001` (`duplicate_approved`, run `answered`, `refund_already_approved`); final: 1 approval (`executed`), 1 refund, 1 billing refund call |
| b. billing committed, the finish not done (the worker exits at `worker.before_complete`), then the customer asks again | `duplicate_approved`; after the retry: billing replayed, job `succeeded` (2 attempts), approval `executed`, 1 refund |
| c. `execution_failed` with a refund in billing (the E9c boundary), then the customer asks again | `duplicate_unresolved`, run `handed_over`, `refund_unresolved`; 1 approval, 1 refund. In v2 this was `refused_already_refunded` |

In E11a the response's `approval_status` is `approved`, the status when the offer read it; the worker executed it moments later. The reply ("approved and being processed") was true when sent.

Not covered: a refund made outside this system, for example in billing's own console between the offer's billing read and its insert. A further check at refund execution was considered and declined. Under the `key` design the order change closes this window, and the check would change the meaning of the `lookup` and `none` comparison designs (`PROTOCOL-ADDENDUM-2.md`).

### Records (F1–F4)

**F1. A prompt change.** Two questions ran under drafter prompt v1, then the active prompt switched to v2, then two more ran. The records answer "which replies used drafter v2?" with exactly the third and fourth runs, and the ledger holds 2 drafter calls under each version.

**F2. Yesterday's wrong answer.**
- **Day 1.** The retry question got a scripted answer that misreads the section: "We retry a failed card payment twice: after 1 day and after 3 days." It passed every runtime check (`answered`): its numbers appear in the cited section, and it cites a retrieved section. Then the billing question ran, the refund was approved and executed.
- **Day 2.** Both runs were investigated:

| Question about day 1 | Run detail `full` | Run detail `summary` |
|---|---|---|
| Which sections, index version, prompts, models, tools? | in the record | in the record |
| What text did retrieval return? | in the record: the cited section contains the third retry ("7 days"), so the error was in generation | not in the record; rebuilt from the retained index version, and the hashes match day 1's |
| What did the model output? | in the record | not in the record |
| What did `get_refund_status(CH-5502)` return? | in the record: `refunded: false` | not in the record; asking billing on day 2 returns `refunded: true`, because the refund has happened since |

The question text appeared 0 times in `logs.jsonl` in both modes. It lives in the conversation store, which is where retention and deletion would apply.

**F3. A side door.** A script called the provider directly 3 times. The provider's log had 5 calls and the gateway's ledger 2: the 3 calls are missing from the ledger. `test_architecture.py` names the one module outside the gateway that imports the providers: `sidedoor.py`. (The run also checks that the side door changed no quota counter. That check can't fail here, because the chat workload has no quota of its own, so it doesn't show anything: Limits, M4.)

**F4. Logs: a strict allowlist** (`observe.py`). A log line may hold:
- system ids;
- opaque identity identifiers from the trusted session (`user`, `customer`);
- codes from one shared error vocabulary;
- enums, counts, durations, hashes, booleans.

It may not hold message text, model output, retrieved text, tool arguments (only their count and a hash), problem strings, citation or section ids, charge or invoice ids, amounts, raw paths, or exception messages. `Logger.log` refuses anything else. The "codes only" rule is about error details; ids, counts and enums are allowed.
- **F4a.** A tool argument of "my card 4242 4242 4242 4242, call +1 555 0100" was refused (`not_owned`). "4242" appears 0 times in `logs.jsonl` and 8 times in the stored step detail (run detail `full`).
- **F4b.** The allowlist is enforced at write time: `Logger.log` refuses a bad line before writing it, so the file can't hold one. F4b rechecks all 1,121 lines the run wrote (0 violations), which confirms that no writer bypassed the logger. It can't detect a bad line, because none can be written. A refused line shows up as a failed run instead (see "Logging is fail-closed" above).
- **Other local files.** The "no question text" claim is about `logs.jsonl`. The stand-in provider's own log, `provider_calls.jsonl`, holds the questions, because it picks its scripted outputs by question.

### Evaluation is not the runtime checks (G1)

Eight labelled questions (`data/eval_set.json`: the expected route, the section to cite, and the facts a correct answer must contain), with scripted answers: 6 correct, 1 with an unsupported price ($300 instead of $250), and F2's misread answer.

- The runtime checks held 1 reply (the unsupported price, `unsupported_value`) and let 7 through.
- The labelled facts check found 6 of those 7 correct. The 1 wrong one is the misread answer, which passed every runtime check.

## Part B: a local model (optional, depends on the model)

```bash
cd python && ./part_b.sh      # needs Ollama and llama3.2:3b; writes results/part-b-ollama.json and part-b-isolation.txt
```

This runs G1's 8 questions through the same system, with one local model for every role.

**What it covers, and what it doesn't.**
- All 8 questions are help-center questions, so only router and drafter calls ran. The billing agent loop, its tools and the approvals ran only with the scripted model.
- A router that always answered `help_center` would also have scored 8 of 8. The routing count doesn't show general routing quality.
- **There were no predictions.** These are observations about one small model on 8 questions, not a benchmark.

**The run (v3).**
- `llama3.2:3b`, digest `a80c4f17acd55265feec403c7aef86be0c25983ab279d83f3bcd3abbcb5b8b72`; Ollama 0.40.19. The `/api/chat` endpoint with `format: "json"`, temperature 0, seed 7.
- Same machine, 2026-11-29 05:42:20–05:42:32 UTC, after the v3 freeze (`freeze ok`). 16 model calls, 12.0 s.
- The ledger names the route aliases (`router-small`, `drafter-medium`) and, separately, the model that answered (`answered_by: llama3.2:3b`).

**Isolation.** `part_b.sh` does it, and anyone rerunning the demo can repeat it:
- it refuses to start if the shared lock exists;
- it waits for 60 s with no other client on port 11434;
- it takes the lock atomically, and releases it on exit;
- it counts Ollama's server-log lines in the run's window. They show 16 `/api/chat` requests, matching the 16 calls, plus the run's own 2 unloads, 1 tags request and 1 version request (`results/part-b-isolation.txt`). That file's line "other clients in the 60 s before the run: 0" restates the script's wait condition; it isn't a separate measurement. `lsof` without root sees only the user's own processes.

`evaluate.py` writes each question's raw model outputs, reply and checks into `results/part-b-ollama.json`, so no extraction step is needed.

| Result | Count |
|---|---|
| Routed as labelled | 8 of 8 |
| Shipped (passed the runtime checks) | 7 |
| Shipped and passed the labelled facts check | 6 |

In this setup, all 16 raw model outputs were identical to v2's run, and the 8 final ones to v1's (`results/v2/`, `results/v1/`). The two that didn't pass both teach something about checks:

- **q1, shipped, scored wrong.** The reply lists the three retries (1, 3 and 7 days) but says the number is "not explicitly stated", and never says "three". The facts check looks for "three", "3 times" or "3 retries", so it scored the reply wrong. A reader would likely call it right but badly hedged. A string-matched label is a proxy, and here it missed.
- **q8, held, correct.** The reply ("The Basic plan includes up to 5 members.") is right, but the model wrote its citations as `<section id="billing-guide#the-basic-plan">` instead of the bare id. The help-center citation check didn't recognize them and held the reply (`citation_not_retrieved`). A runtime check withheld a correct answer over a formatting difference.

## Limits

- **The model is scripted** in every reported scenario. The results are about the system's mechanics: which component catches what, and what state follows. They are not about how often a model fails.
- **One process and one worker, called in-process for determinism.** There is no network between components: a timeout is simulated on the fake clock, and nothing is still in flight after it. The HTTP server handles one request at a time (a lock around SQLite). It is for trying the demo, not for production.
- **The stand-ins have rules chosen for the demo:** no refund cap per charge (above); fixed rate windows; a scripted provider that picks outputs by question and role.
- **The checks are simple, and some fail in both directions.**
  - The numbers check compares digits; the action-claim check is a regular expression.
  - C8b shows a reply that passes the numbers check because the source is the attack.
  - Part B's q8 shows a correct reply held over a citation format; its q1 shows a label that missed a right answer.
- **Found in review and documented, not changed in code** (the addendum fixed H1, M2, M3 and M6):
  - **M1. A lease is checked by the worker's name, not by a per-attempt token.** If two workers share a name (`--id` defaults to `w1`), a stale worker's `complete` can be accepted and the current holder refused. Give each worker its own id; a real queue would use a lease token.
  - **M4. F3's quota check can't fail** (above).
  - **M5. Some recorded values are observed but not asserted by `report.py`:**
    - F2 summary mode's `model_output_in_record` and `record_has`;
    - D1's deferral counts and shared-quota totals;
    - E7's `last_error`;
    - C8's `retrieved_post`.

    C3's "1.6 s" is derived from the configured latencies, and not recorded as a separate value. A2's "the customer came from the session" holds by construction: the tool takes no customer argument, and C8c shows an argument naming one is refused.
  - **M7.** The ledger records the model that answered (`answered_by`, v2). The registry still lists `provider:alias` pairs, not resolved model versions.
  - **M9. Who owns the run.** The service opens and closes runs, orchestration decides their outcome, and `store.py` enforces the state machine. Every module writes through one shared `app.db` connection, so table ownership is a convention the import test can't see.
  - **M11. The batch path trusts the operator.** A batch ticket names its customer in the request body, checked only against the directory. Any operator can start an investigation (and a refund offer) for any customer and read the draft. A real system would take the customer from the ticket system.
  - **L12. HTTP edge cases.** A malformed `Content-Length` now gets a bare 500 from the server's last catch-all instead of a dropped connection. A negative one reads no body.
  - **L13.** Quota deferrals leave `failed` runs (`quota_deferred`), which look like failures.
  - **L14.** `decide()` (check status, submit the job, update the approval) is not one transaction. It is safe here only because of the server's request lock.
  - **Round 2, documented** (addendum 2 fixed the window, round 2's H1):
    - **M2:** logging is fail-closed (E10 above).
    - **M3:** the rule binds one charge id (E8 above).
    - **L1:** a permanently failed approval locks the charge out (E8 above).
    - **L4, tracked as cleanup and not changed:** `service.set_approval_status` is no longer used; a unit test is still named `…fencing`; a dead-letter hook that raised inside `lease()` would leave that job first in line on every lease.
- **What a real deployment would change:**
  - authentication from an identity provider, not a token file;
  - a database server and a connection pool instead of SQLite and a lock;
  - a managed queue with lease tokens, or a durable workflow engine for long waits (Article #47);
  - a gateway shared by several applications, or an off-the-shelf one;
  - traces exported to a tracing backend (Article #34);
  - an audit record of its own, apart from traces (Article #41);
  - a review desk with roles and expiry (Article #40);
  - per-tenant isolation (Article #50);
  - streaming replies (Article #19);
  - retrieval with embeddings and reranking (Articles #12–#17);
  - versioned prompts and models with stored-state compatibility (Article #51).
- **Not covered:** streaming, long-term memory, caching, cost pricing, multi-tenancy, and concurrency beyond the two workers of E4.

## Files

| File | What it is |
|---|---|
| `PROTOCOL.md` | The questions, the system, the settings, and every v1 prediction, written before any code |
| `PROTOCOL-ADDENDUM.md` | The review's four fixes, the rules, the error vocabulary, the log allowlist, and the 13 new predictions, written before the v2 code |
| `PROTOCOL-ADDENDUM-2.md` | The read-order fix for the remaining window, and the 3 new predictions, written before the v3 code |
| `data/settings.json`, `world.json`, `accounts.json`, `prompts.json` | Settings; fictional charges; users (token hashes); versioned prompts |
| `data/fixtures.json`, `eval_set.json` | Scripted model outputs; the labelled evaluation set |
| `data/documents/`, `data/injected/` | The help center (copied unchanged from 01); the community post for C8 |
| `python/edge.py` ... `python/worker.py` | The system (table above) |
| `python/sidedoor.py`, `architecture.py`, `test_architecture.py` | The deliberate side door; the import checks; the boundary tests |
| `python/test_system.py` | 37 unit tests in all, with `test_architecture.py` |
| `python/scenarios.py`, `run.py`, `report.py`, `compare.py`, `freeze.py` | Scenarios, run, check against the protocols, compare repeats, freeze |
| `python/evaluate.py`, `part_b.sh` | The evaluation harness (G1) and Part B, with its isolation wrapper |
| `results/` | v3: the freeze, three reports, the comparison, the negative control, the third run's full results, the unit tests, Part B's results and isolation counts |
| `results/v1/`, `results/v2/` | The first and second freezes and their results, unchanged |

## Deviations

- **Addendum 1's "no window between the rules" is false for the read order v2 implemented** (E11). It is superseded by `PROTOCOL-ADDENDUM-2.md`; addendum 1 is not edited.
- **The error vocabulary was incomplete.** `PROTOCOL-ADDENDUM.md` lists request codes, run reasons, job errors and problem codes. It leaves out two groups of codes v1 already used, which the log guard has to accept:
  - the tool layer's error codes (`tool_not_allowed`, `invalid_arguments`, `argument_provenance`, `already_refunded`);
  - the status values of runs, jobs, approvals and gateway attempts.

  Both were added to the vocabulary in `observe.py`, and nothing else was.
- **Route templates are logged without the method.** The addendum gives `POST /approvals/{id}` as an example of `endpoint`, but its own token rule excludes spaces. The log line therefore carries `method` and `endpoint` (`/approvals/{id}`) separately.
- **Two clarifications from the user's review of the addendum,** recorded here because the addendum is hashed:
  - "The run is visible as `running` with no recent steps" describes one possible symptom of a persistence failure, not a guaranteed state.
  - "Record only bounded codes and exception types" restricts error details; logs also carry ids, counts, durations, hashes and enums.

## Review

- **Round 1.** An independent reviewer (a separate Claude agent, working in a scratch copy, with no model run) reran the tests, three runs, the report and the negative control on v1, and reproduced the published hash. It found no critical issue and no exactly-once claim. It reported 2 high, 13 medium and 15 low findings, and the author verified each one, nine of them with the reviewer's own probes. With the user's approval, four were fixed under the addendum (H1, M2, M3, M6); the rest are documented above, or corrected in this README and the article. This is a check by a second model, not by a person.
- **Round 2,** on v2. The same reviewer, in a fresh copy, reproduced v2 exactly (109 of 109, `35aa3bbe...`), confirmed v1 byte-identical, and found every probe prediction held. It confirmed the four fixes adversarially: interleaved offers, the hook's rollback, codes in every record, no free-text path into the logs. It found 1 high (the window, fixed under addendum 2), 3 medium (F4b can't fail, fail-closed logging, the rule binds one charge id: all documented) and 6 low (documented or tracked). The author verified each finding with the reviewer's probes.
- **Technical review,** of the article against v3 (a fresh Claude agent, in a scratch copy, with no model run; a check by a second model, not by a person):
  - It reproduced v3 exactly: 37 tests, `freeze ok`, 114 of 114 checks, `results.json` SHA-256 `e9ef2e7b...`.
  - It reran p16 in an adapted form that runs the worker at both points; neither created a second approval. p15 still creates two approvals for the two charges of one pair, as documented under E8.
  - Its findings were about the article's wording, not the demo's code, and were applied to the article.
