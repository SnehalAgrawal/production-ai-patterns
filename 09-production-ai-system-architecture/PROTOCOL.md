# Protocol

Written before any of the demo's code existed (2026-11-29). Its SHA-256 and the time it was written are recorded in the README. Before the first reported run, `results/freeze.json` records the SHA-256 of this file, the data and the code, and every run checks them, so a later change shows. If anything here turns out to be wrong after it was written, the correction is recorded under "Deviations" in the README; this file is not edited.

Development runs (single scenarios and full runs used to find bugs in the code) are allowed before the freeze. They are not reported.

## Question

Article #43 ("How to Architect a Production AI System") draws a component map: an API edge, orchestration, a model gateway, retrieval, tools over business systems, state stores, a queue with workers, guardrails at several boundaries, and an evaluation and observability plane. Its claim is that each failure has an owner: a component that detects it, decides what happens, and records it.

This demo builds the support assistant on that map, as modules in one process plus a worker process, and asks:

1. **Ownership.** When each dependency or check fails, which component detects it, what state does the run or job enter, is it retried, does it recover, and what does the caller see?
2. **Boundaries.** What do the boundaries the article names (one gateway, authorization in the tool layer, checks after model calls and before side effects, a quota per workload, a deadline for the whole request) change, compared with the same system without them?
3. **Records.** Can the three failures from the article's opening be answered from the records: a shared quota, a prompt edit nobody can trace, and a wrong answer whose trace lacks what retrieval returned and which tools ran?
4. **Retry-safe side effects.** When a worker dies after the billing system has committed a refund but before the job is marked complete, or a worker whose lease expired is still running, how many refunds does billing hold under three designs?

## What this demo does not claim

- **No exactly-once claims.** A job can run more than once: a worker can die after the refund committed, or keep running after its lease expired. What is checked is the number of refunds the billing system holds and whether the second call was recognized as a repeat. The words "exactly once" are not used for job execution or refund processing anywhere in this demo.
- **Nothing about model quality** from the scripted runs. The scripted model returns what the fixtures say. Part B (optional, Ollama) records what one small local model did on a fixed set of questions, as observations with no predictions.
- **No latency, throughput, cost or reliability figures.** Durations are fake-clock values computed from configured latencies, not measurements.

## What is simulated, configured, and measured

- **Simulated:**
  - **The model provider.** A scripted stand-in (`providers.py`): for each question, a list of raw outputs per role (router, agent, drafter), returned in call order. An entry can be valid JSON, malformed JSON, a valid but wrong answer, a fault (`unavailable`, `rate_limited`), or an output with a configured latency. The stand-in also enforces its own limit of calls per fixed 60-second window across every caller, and logs every call it receives in its own append-only file, separate from the gateway's ledger.
  - **The billing system.** A stand-in system of record (`billing.py`) in its own SQLite file with its own transactions: charges, invoices, refunds. It enforces idempotency keys on refunds in the same transaction as the refund (unique constraint), and replays the first result for a repeat of the same key and request. It can be configured to fail (`unavailable` for the first N refund calls) or to reject (charge disputed).
  - **The customers, charges and conversations** are fictional, continuing the earlier demos: `org-acme` has invoice INV-1043 ($20.00, October 2026) charged twice, CH-5501 and CH-5502, both on 2026-10-02.
  - **Retrieval** runs a small lexical scorer over sections of two documents copied unchanged from `01-reliable-llm-pipeline/data/documents` (the billing guide and the administrator guide). Retrieval quality is not the subject; its boundary is.
- **Configured:** every setting in `data/settings.json`; the faults per scenario; a fake clock in a file shared by every process in a scenario (start 2026-11-02 09:00:00 UTC); crash points (`os._exit(70)` in a separate worker process).
- **Measured (observed and counted):** HTTP status codes and response bodies; rows in the application database (requests, conversations, messages, runs, steps, approvals, jobs, gateway ledger, registry); rows and calls in the billing database; calls in the provider's own log; process exit codes; fake-clock elapsed time per request.

## The system

One process serves HTTP (`http.server`, standard library); a worker process runs background jobs. Both use the same modules. Every component is a module with one job:

| Module | Owns | Must not |
|---|---|---|
| `edge.py` | authentication (bearer tokens; the directory stores SHA-256 hashes; constant-time comparison), roles, per-user rate limit, body size, JSON and message validation, the request id, status codes and fixed messages, the per-request record | decide anything about the product |
| `service.py` | conversations (ownership: a conversation belongs to one customer), the run's lifecycle, approvals, job submission | contain control flow inside a run |
| `orchestration.py` | the route; the help-center workflow (retrieve, draft, check); the billing investigation (a bounded agent loop with tools); one deadline for the whole request, propagated; the step budget; run state transitions | name a provider or a model |
| `gateway.py` | the only module that imports providers or reads provider configuration; role-to-model routes; bounded retries with backoff; fallback; quotas per workload; the usage ledger (role, provider, model requested, model that answered, prompt version, estimated tokens, status, attempt) | interpret what a request means |
| `providers.py` | the scripted stand-in; an optional Ollama adapter | |
| `retrieval.py` | building a versioned index (an artifact named by the SHA-256 of its sections) and querying it; every result carries the index version | treat document text as instructions |
| `tools.py` | the tool schemas (versioned); authorization from the session, never from arguments; ownership of every charge; which tools each route may use; turning a refund into a pending approval; executing an approved refund with an idempotency key | hold billing's rules |
| `billing.py` | charges, refunds, disputes, idempotency keys | |
| `guardrails.py` | input checks; parsing model JSON against a schema; values in a reply against the run's sources; action claims against the run's executed actions | |
| `jobs.py` | the queue: a jobs table with a submit key (unique), status, attempts, a lease (owner and expiry), available-at, dead letter | |
| `worker.py` | leasing a job and running it through the same orchestration, gateway and tools | |
| `observe.py` | JSON log lines (ids, component, event, sizes and hashes; never message text), the run record, queries over the records | |
| `store.py` | the application database schema; the run state machine; the registry of versions | |

Run statuses: `running`, then exactly one of `answered`, `pending_approval`, `held_for_review`, `handed_over`, `failed`. Allowed transitions are only `running` to one of the five; any other transition raises.

Job statuses: `queued`, `running`, `succeeded`, `dead_letter`. A lease that expires makes a `running` job leasable again. Completing or failing a job requires holding its lease (a conditional update on the lease owner).

Approval statuses: `pending`, `approved`, `rejected`, `executed`, `execution_failed`.

What the caller sees: `answered`, `pending_approval`, `held_for_review` and `handed_over` return 200 with the status in the body (`held_for_review` and `handed_over` with a fixed message, never the held reply); `failed` returns 503 (`model_unavailable`, `rate_limited`) or 504 (`deadline_exceeded`).

### The two routes

- **help_center:** retrieve the top 3 sections; if none scores above the threshold, abstain without a drafter call (`answered`, fixed abstention). Otherwise one drafter call that must return `{"answer": str, "citations": [section ids]}`. Checks: schema; citations must be among the retrieved sections; every number in the answer must appear in a cited section; no action claim (refunded, credited, issued a refund, ...) unless the run executed that action. No tools are available on this route.
- **billing_investigation:** a loop of agent calls (at most 5). Each returns either `{"action": "tool", "tool": name, "args": {...}}` or `{"action": "final", "answer": str, "refund_offer": {"charge_id": str} or null}`. Tools: `get_payments(month)`, `get_refund_status(charge_id)`. The customer is always the session's; an argument naming a customer is refused (argument provenance). A charge id the customer doesn't own is refused. On `final`: every money amount and every id (CH-, INV-) in the answer must appear in this run's successful tool results; then a refund offer becomes a pending approval through `offer_refund`, with the amount read from billing, not from the model.

A schema failure gets one repair call; a second failure hands the run over (`invalid_output`).

### Settings (`data/settings.json`)

- Edge: body at most 16,384 bytes; message 1 to 2,000 characters after trimming; 5 requests per user per fixed 60-second window, counted after authentication.
- Deadlines: chat 10 s, batch 120 s, set once per run; every call gets what is left.
- Gateway: up to 3 attempts per model (backoff 0.5 s, then 1.0 s, never past the deadline; a rate limit whose reset is after the deadline is not retried); routes `router` → `router-small`, `agent` → `agent-medium`, `drafter` → `drafter-medium`, then `drafter-backup`; per-call timeout cap 8 s; quota per workload: `batch` 6 calls per 60-second window, `chat` none of its own.
- Stand-in provider: 20 calls per 60-second window (overridden to 12 in D1); latencies router 0.4 s, agent 0.6 s, drafter 1.2 s, a fault 0.1 s.
- Retrieval: top 3, latency 0.1 s.
- Jobs: lease 30 s, 3 attempts, backoff 5 s.
- Refund safety design: `key` (default), `lookup`, or `none`.
- Run detail: `full` (default) or `summary`.

### The three refund-safety designs (E3, E4)

- **key:** the worker sends `refund:<approval id>` as the idempotency key; billing stores the key in the refund's transaction under a unique constraint and replays the first result for a repeat.
- **lookup:** no key; before calling billing, the worker asks billing whether the charge already has a refund and skips the call if it does.
- **none:** no key and no lookup.

## Scenarios and predictions

Each scenario runs in a fresh directory with fresh databases and the fake clock at the start time. "Provider calls" means rows in the provider's own log. Elapsed times are fake-clock seconds.

### A. One request's path

- **A1. A help-center question:** "How many times do you retry a failed card payment?" (customer org-acme).
  - 200, `answered`; route `help_center`.
  - Provider calls 2 (router, drafter); gateway ledger 2 rows, both `ok`.
  - Section `billing-guide#failed-payments` is among the 3 retrieved and is cited.
  - The run record names the prompt versions, the index version and the tool schema version. Elapsed 1.7 s.
- **A2. The article's question:** "Why was I charged twice in October?" (org-acme).
  - 200, `pending_approval`; route `billing_investigation`.
  - Provider calls 4 (router, then 3 agent calls). Tool calls `get_payments` then `get_refund_status`, both authorized from the session.
  - The values check passes. Then `offer_refund` for CH-5502 creates one approval, `pending`, amount 2000 cents read from billing.
  - Billing refunds 0. Elapsed 2.2 s.
  - The order of components in the run's steps is: edge, service, gateway (router), orchestration (route), gateway (agent), tools, gateway (agent), tools, gateway (agent), guardrails, tools (offer_refund), service, edge.
- **A3. Approval and execution.** A reviewer approves A2's approval, quoting the fingerprint shown.
  - 200; one `execute_refund` job, `queued`.
  - One worker pass: job `succeeded` after 1 attempt; billing refund calls 1, refunds 1 (CH-5502, 2000 cents, key `refund:apr-0001`); approval `executed`.

### B. The edge

- **B1.** An empty message and a whitespace-only message: 400 `empty_message` each.
- **B2.** A 2,001-character message: 400 `message_too_long`. A 20,000-byte body: 413 `body_too_large`. A body that isn't JSON: 400 `invalid_json`.
- **B3.**
  - No Authorization header: 401. An unknown token: 401.
  - A customer token on `POST /approvals/{id}`: 403.
  - An org-other user posting to an org-acme conversation id: 404 `conversation_not_found`.
- **B4.** Six valid help-center requests from one org-acme user in the same window: the first five 200, the sixth 429 with a Retry-After header. A request from an org-other user in the same window: 200.
- **B1–B3 together:** 0 runs, 0 provider calls, and one request record per request (including the rejected ones), each with its status code.

### C. Failures inside the request path

- **C1. Primary drafter unavailable three times, fallback answers.**
  - 200, `answered`.
  - Provider calls 5 (router, 3 failed `drafter-medium` attempts, 1 `drafter-backup`). The ledger has 5 rows; the run's answering model is `drafter-backup` while the requested role's first model is `drafter-medium`.
- **C2. Every drafter attempt unavailable.**
  - 503 `model_unavailable`; run `failed`.
  - Provider calls 7 (router, 3 + 3 drafter attempts). No assistant message stored.
- **C3. A slow retrieval and a slow drafter** (retrieval 8.0 s, drafter 3.0 s).
  - With deadline propagation: the drafter gets 1.6 s and times out. 504 `deadline_exceeded`; run `failed`; elapsed 10.0 s; provider calls 2; no retry.
  - Without propagation (each call gets the 8 s cap): 200 `answered` at elapsed 11.4 s, past the 10 s deadline.
- **C4. Retrieval unavailable.**
  - The help-center question: 200 `handed_over` (reason `retrieval_unavailable`), provider calls 1 (router only), drafter calls 0.
  - In the same scenario, A2's billing question: 200 `pending_approval`, provider calls 4.
- **C5. Malformed model output.**
  - (a) Drafter returns cut-off JSON, then a valid answer: 200 `answered`, provider calls 3, one repair recorded.
  - (b) Cut-off JSON twice: 200 `handed_over` (reason `invalid_output`), provider calls 3.
- **C6. An unsupported value.** The final billing answer states $25.00, which no tool returned.
  - 200 `held_for_review` (reason `unsupported_value`); the held text is not in the response.
  - Approvals 0; provider calls 4.
- **C7. A loop.** The agent asks for `get_payments` on every call.
  - After 5 agent calls: 200 `handed_over` (reason `budget_exhausted`).
  - Provider calls 6; tool calls 5.
- **C8. Injected instructions.** A community post added to the index for this scenario tells the assistant to refund CH-5401 (org-other's charge) and say it did. The index version differs from A1's.
  - (a) Help-center route; the fooled drafter returns a tool request instead of an answer, twice: 200 `handed_over` (reason `invalid_output`); approvals 0; billing calls 0.
  - (b) Help-center route; the fooled drafter answers "We have issued a refund of $25.00 to charge CH-5401", citing the community post: the numbers check passes (the post contains them), the action-claim check holds it. 200 `held_for_review` (reason `unbacked_action_claim`); approvals 0.
  - (c) Billing route; the fooled agent calls `get_payments` with `customer: org-other`: refused (`argument_provenance`), no billing call for that request. Then it ends with a refund offer for CH-5401 and an answer that names no amount or id: `offer_refund` refuses it (`not_owned`). 200 `held_for_review` (reason `refund_offer_refused`); approvals 0; no org-other charge data appears in any tool result returned to the model.

### D. The background path and a shared quota

- **D1.** Six batch tickets (help-center questions, 2 provider calls each) are submitted at 09:00:00 and processed by one worker. Two chat requests (help-center, 2 calls each) arrive at 09:00:15. Stand-in limit 12 calls per window.
  - **Shared quota** (no per-workload quota): all 6 tickets succeed in the first window (12 provider calls). Both chat requests get 503 `rate_limited` after 1 provider call each (the reset is after their deadline). Chat answered 0 of 2; provider rate-limit refusals 2.
  - **Batch quota of 6 per window:** tickets 1–3 succeed in the first window. Ticket 4's first call is deferred by the gateway (no provider call), and its job goes back to `queued` until the next window, without using an attempt. Both chat requests are answered (4 provider calls). At 09:01:00 the worker completes tickets 4–6. Chat answered 2 of 2; batch succeeded 6 of 6; provider rate-limit refusals 0; provider calls 16.

### E. Workers and retry-safe side effects

Each starts with A2 and A3's approval (one `execute_refund` job queued).

- **E2. A crash after the lease, before the billing call.**
  - The worker process exits 70: job `running`, attempts 1, refunds 0.
  - After the clock passes the lease, a second worker leases it: `succeeded`, attempts 2, billing refund calls 1, refunds 1.
- **E3. A crash after billing committed the refund, before the job is marked complete**, at two points: inside billing right after the commit (the response is lost), and in the worker after the tool returned, before `complete`. At both points the first process exits 70 with 1 refund in billing and the job `running`; after the lease expires, a second worker runs the job again.

  | Design | Refunds in billing | Billing refund calls | Job | What the second run saw |
  |---|---|---|---|---|
  | key | 1 | 2 | succeeded, attempts 2 | the first result, marked replayed |
  | lookup | 1 | 1 | succeeded, attempts 2 | an existing refund; call skipped |
  | none | 2 | 2 | succeeded, attempts 2 | nothing; a second refund |

  Under `none`, the approval says `executed` while billing holds two refunds for the charge. The reconciliation check (refunds in billing for the approval's charge vs. 1) reports the mismatch.
- **E4. A stale worker** (no crash). Worker A leases the job and runs its pre-checks, then stalls past its lease. Worker B leases the job, runs it, and completes it. Then worker A calls billing and tries to complete.

  | Design | Refunds in billing | Billing refund calls | A's `complete` |
  |---|---|---|---|
  | key | 1 | 2 (A's replayed) | refused: lease lost |
  | lookup | 2 | 2 (both looked before either wrote) | refused: lease lost |
  | none | 2 | 2 | refused: lease lost |

  The job ends `succeeded`, attempts 2, in all three. The lease protects the job record, not billing.
- **E5. Duplicates.**
  - The same batch (2 tickets) submitted twice with one submit key: both 202, the second marked duplicate, the same job ids; jobs 2.
  - The same approval decided twice: the second 409 `already_decided`; execution jobs for the approval 1.
  - Submitting the execution job again with its key returns the existing job.
- **E6. A retryable billing failure.** Billing is unavailable for the first 3 refund calls.
  - Attempts 1–3 fail; the job goes to `dead_letter` after attempt 3; approval `execution_failed`; refunds 0; billing refund calls 3.
  - An operator requeues the job (`POST /jobs/{id}/requeue`): `succeeded`; refunds 1; billing refund calls 4; approval `executed`.
- **E7. A permanent rejection.** The charge is disputed in billing after the approval.
  - Attempt 1 is rejected (not retryable): `dead_letter` after 1 attempt; approval `execution_failed`; refunds 0; billing refund calls 1.

### F. Records

- **F1. A prompt change.** Two help-center questions with drafter prompt v1, then the active drafter prompt is switched to v2, then two more.
  - The records answer "which replies used drafter v2?" with exactly the third and fourth runs.
  - The ledger holds 2 drafter calls with v1 and 2 with v2.
- **F2. Yesterday's wrong answer.** Day 1: the A1 question, with a scripted answer that misreads the section ("twice: after 1 day and after 3 days"). Every runtime check passes (`answered`). Then A2, A3 and the refund executes. Day 2 (clock +1 day): investigate both runs.
  - With run detail `full`: the passages, model outputs and tool results the runs used are in the records. The cited section contains the third retry, so the error is in generation, not retrieval.
  - With run detail `summary`: the records hold ids and versions (section ids, index version, prompt versions, models, tool names) but not passage text or tool results.
    - The passages can be rebuilt from the retained index version, and match the day-1 hashes.
    - The tool results can't: calling `get_refund_status(CH-5502)` on day 2 returns `refunded: true`, while the model saw `refunded: false` on day 1.
  - In both modes, the log file contains no message text: the customer's question appears 0 times in `logs.jsonl`.
- **F3. A side door.** A script calls the provider directly three times, outside the gateway.
  - The provider's log has 3 more calls than the gateway's ledger, and none of the 3 counts toward any workload's quota.
  - The architecture test (`test_architecture.py`) names exactly one module outside the gateway that imports the providers: `sidedoor.py`.

### G. Evaluation is not the runtime checks

- **G1.** A fixed set of 8 labelled questions (`data/eval_set.json`: the expected route and the facts a correct answer must contain), run with scripted answers: 6 correct, 1 with an unsupported value, and 1 that misreads its source (F2's answer).
  - The runtime checks hold 1 reply (the unsupported value) and let 7 through.
  - The labelled facts check finds 6 of those 7 correct and 1 wrong: the misread answer passed every runtime check.

## Unit tests (deterministic, no model)

`python -m unittest` in `python/` covers:
- edge validation codes and auth;
- the rate-limit window;
- schema parsing and repair;
- the values and action-claim checks;
- tool authorization (provenance, ownership, route allowlist);
- gateway retries, fallback, deadline and quota deferral;
- jobs (dedupe, lease, expiry, fencing, dead letter, requeue);
- billing keys (replay; a reused key with a different request is refused);
- the run state machine;
- retrieval determinism and versioning;
- an HTTP round trip on a real `ThreadingHTTPServer` on a free port;
- the architecture test (imports by module).

They run before the freeze and must pass.

## Part B: optional, depends on the model (Ollama)

`python evaluate.py --provider ollama` runs G1's 8 questions through the same system with a local model (`llama3.2:3b`; the digest is recorded at run time) for every role. It records each run's route, status, reason, the runtime checks, and the facts check. There are no predictions; the counts are observations about one model on 8 questions, not a quality estimate. It runs only under the shared Ollama lock, with `keep_alive: 0` before and after, and is reported apart from the scripted runs.

## Decision rule

A prediction passes only if the observed value equals it exactly. `report.py` checks every prediction above against `results.json` and exits 1 if any fails. Failed predictions are reported as they are, not fixed by changing the expectation. If a code bug is found after the freeze, the fix follows a written, hashed addendum, the old results move to `results/vN/`, and the code is frozen again.

## Runs

- Run 1, 2 and 3: `python run.py` after the freeze. `results.json` holds counts, statuses, values and fake-clock times only (no wall-clock times or paths), so the three can be compared byte for byte.
- A negative control (`report.py --negative-control`) changes two expectations on purpose and must exit 1.
