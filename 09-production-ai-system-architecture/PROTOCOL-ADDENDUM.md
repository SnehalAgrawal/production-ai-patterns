# Protocol addendum 1

Written after an independent review of the first freeze (v1, frozen 2026-11-29 04:03:34 UTC) and before any code was changed for it. `PROTOCOL.md` is not edited. This file is hashed before implementation; its SHA-256 and the time it was written are recorded in the README. When the implementation is frozen again, `results/freeze.json` covers this file too.

The v1 results move to `results/v1/` unchanged, including `results/v1/freeze.json`, and are not reinterpreted. Development runs are allowed before the new freeze and are not reported.

**Revision history (all before any implementation).** A first draft (2026-11-29 04:46:42 UTC, SHA-256 `1aaa6e1b...`) was reviewed by the user, who asked for three corrections:
- state the number of new scenarios (13);
- explain the crash points, including what the reviewer's probe p4 tested;
- bound the unexpected-error guarantees to what can actually be persisted.

They also asked for two clarifications: the neutral `execution_failed` reply, and how `user` and `customer` are described. This file is the revised version. The first draft is kept outside the repository, at `~/personal/_backups/article-43/`.

## Why

The review (a separate Claude agent; checked by a second model, not by a person) reproduced four gaps in the demo's central reliability story. The author confirmed each one with the reviewer's probes:

- **H1.** The idempotency key `refund:<approval id>` makes a retry of one approved refund recognizable. It does not stop a second approval for the same charge: asking the billing question twice produced two approvals and two refunds under the `key` design (probe p1).
- **M2.** The job and the approval could disagree after recovery:
  - a job dead-lettered by lease expiry left its approval `approved` (p3);
  - a crash between marking the job complete and updating the approval left the job `succeeded` and the approval `approved`, and nothing retried (p4).
- **M3.** Exceptions nobody anticipated had no owner. An unscripted question raised out of `App.handle`, left the run `running`, wrote no request record, and over HTTP dropped the connection (p8). A reused billing key crash-looped the worker (p9).
- **M6.** `logs.jsonl` carried model-chosen text: tool arguments as written, problem strings with amounts, citation ids (p6).

The other findings (M1, M4, M5, M7 except one ledger column, M9, M11, L12–L14) are not changed in code here. They are documented as limitations in the README. M13 is addressed only through the Part B procedure below.

## Two separate rules about refunds

They are named separately everywhere:

1. **A retry of one approved refund is recognized.** This is unchanged: billing enforces `refund:<approval id>` in the refund's transaction.
2. **At most one open approval per charge.** This is new: a business rule enforced in the application database.

### Charge identity and open approvals

- A charge is identified by billing's `charge_id` (`CH-...`), which is unique in billing. Ownership by the session's customer is checked first, as in v1.
- **Open:** `pending`, `approved`, `execution_failed`. An approval that failed execution is unresolved until an operator acts, so it stays open.
- **Closed:** `rejected`, `executed`. A rejection closes that approval only. A later offer for the same charge gets a new approval id, and the rejected one stays recorded.
- **Enforcement:** a partial unique index, `one_open_approval_per_charge`, on `approvals(charge_id)` where the status is open. `offer_refund` inserts with `ON CONFLICT DO NOTHING` and reads back the row that holds the index. It does not rely on the server's request lock.

### What `offer_refund` does (checked in this order) and how the run ends

The run's reply is a fixed message whenever the offer did not create a new approval, because the model's draft was written before the offer's outcome was known. The chat response gains one field, `approval_status`, so the caller sees the approval's actual status. No run status changes meaning.

| # | State found | Offer outcome (recorded on the step) | Run status, reason | Reply |
|---|---|---|---|---|
| 1 | The charge isn't the customer's | `refused_not_owned` | `held_for_review`, `refund_offer_refused` | fixed (as v1) |
| 2 | Billing already holds a refund for the charge (any key) | `refused_already_refunded` | `held_for_review`, `refund_offer_refused` | fixed |
| 3 | An open approval exists, status `pending` | `duplicate_pending` | `pending_approval`, `refund_already_requested` | fixed: a request for this charge is already waiting for approval |
| 4 | An open approval exists, status `approved` | `duplicate_approved` | `answered`, `refund_already_approved` | fixed: a refund for this charge has already been approved and is being processed |
| 5 | An open approval exists, status `execution_failed` | `duplicate_unresolved` | `handed_over`, `refund_unresolved` | fixed: a refund request for this charge is with our team, who will follow up. It is neutral about whether billing committed: it says neither that the refund happened nor that it didn't, because an `execution_failed` approval can have a refund in billing (the boundary described below) |
| 6 | Otherwise (none, or only rejected approvals) | `created` | `pending_approval` (reason null, as v1) | the model's answer (as v1) |

In rows 3–5 the response carries the existing approval's id and status. Row 5 uses `handed_over` because a person (an operator) has to resolve it. Its reason, `refund_unresolved`, is distinct from every v1 reason.

No window between the rules: an approval stays `approved`, which is open, until the transaction that marks it `executed`. By then billing already holds the refund, so row 2 applies.

## State transitions that share a database are atomic

Jobs and approvals are both in `app.db` and move together. Billing is a separate database, so that boundary cannot be atomic, and the idempotency key covers it on retry.

- **Finishing a refund.** `service.finish_refund()` runs one `BEGIN IMMEDIATE` transaction on the application connection. It marks the job `succeeded` (conditional on the lease owner, as v1) and the approval `executed`, then commits. If the lease was lost, both are rolled back. A new crash point, `worker.finish.after_job_update`, sits between the two updates inside the transaction.
- **Every path to the dead letter** (`jobs.fail()` and the "lease expired on the last attempt" branch of `jobs.lease()`) calls a hook inside the transaction that moves the job.
  - The hook's signature is `on_dead_letter(db, job, error_code)`. It receives that transaction's connection and must use it. It must not open a connection, begin, commit or roll back.
  - The service registers one hook. For `execute_refund` jobs, it sets the approval to `execution_failed` with the error code. `jobs.py` stays generic.
  - A unit test forces a rollback after the hook ran, and checks that the approval change was rolled back with the job change.
- **The crash points around finishing a refund.** There are three, and they test different things:

  | Crash point | Where | What it tests | Status |
  |---|---|---|---|
  | `worker.before_complete` (v1, used by E3) | after billing answered, **before** the finish transaction begins | a crash after billing's commit, with nothing in `app.db` changed yet: the retry and the idempotency key | kept; E3's predictions unchanged |
  | The reviewer's probe p4 (v1 only; not a crash point in the code) | between two separate writes. p4 calls `jobs.complete()` directly, then kills the process before the approval update | v1's two-write sequence, which left the job `succeeded` and the approval `approved` | **superseded by E9a.** The worker no longer takes this path: it finishes only through `finish_refund`. p4 rerun unchanged would still show v1's state, because it calls `jobs.complete()` outside `finish_refund`, a path the application no longer uses. Re-expressed through the worker, p4 is E9a |
  | `worker.finish.after_job_update` (new, E9a) | **inside** the finish transaction, after the job update and before the approval update | the invariant: a crash between the two updates rolls both back, and the retry then finishes them together | new |

- **The boundary that remains (defined, documented).** A worker can die after billing commits, on the job's last attempt. The job then dead-letters and the approval says `execution_failed` while billing holds the refund. `execution_failed` means "not confirmed", not "didn't happen". An operator requeue runs the job again, and billing's key replays the first result.

## One safe error vocabulary

The service, edge, worker, store and logger record only:
- **bounded codes** from the vocabulary below;
- **exception types:** the class name, validated as a token of at most 64 characters.

They never record exception messages. The HTTP response for an unexpected error is always the generic `{"error": "internal_error"}`.

- **Request codes (edge):** `unauthorized`, `forbidden`, `not_found`, `rate_limited`, `body_too_large`, `invalid_json`, `empty_message`, `message_too_long`, `invalid_message`, `invalid_conversation_id`, `conversation_not_found`, `invalid_batch`, `invalid_ticket`, `job_not_found`, `not_dead_lettered`, `invalid_decision`, `approval_not_found`, `already_decided`, `fingerprint_mismatch`, `run_not_found`, `internal_error`.
- **Run reasons:** the v1 reasons (`model_unavailable`, `rate_limited`, `deadline_exceeded`, `quota_deferred`, `retrieval_unavailable`, `invalid_output`, `unsupported_value`, `unbacked_action_claim`, `citation_not_retrieved`, `refund_offer_refused`, `budget_exhausted`, `router_handover`, `abstained`), plus `refund_already_requested`, `refund_already_approved`, `refund_unresolved`, `internal_error`.
- **Job errors** (in `jobs.last_error`, `job_events`, `approvals.result`): `billing_unavailable`, `charge_disputed`, `no_such_charge`, `not_owned`, `key_reused`, `approval_not_approved`, `lease_expired_on_last_attempt`, `model_unavailable`, `rate_limited`, `deadline_exceeded`, `internal_error`.
  - In v1 these fields held exception messages (e.g. "billing is unavailable", "lease expired on the last attempt"). They now hold codes.
- **Problem codes** (guardrails): `schema_invalid`, `tool_request_without_tools`, `unsupported_amount`, `unknown_id`, `number_not_in_sources`, `citation_not_retrieved`, `unbacked_action_claim`.
  - The problem strings remain only in the stored step detail (run detail `full`), never in logs.

## Unexpected errors have owners

What a catch-all can guarantee depends on whether the store still works, so the guarantees are stated separately:

- **An unexpected error in orchestration, with the store available.** `service.chat` catches any unexpected exception from orchestration, except a quota deferral. It ends the run `failed` / `internal_error`, records `error_type` on the step, and stores no assistant message. The edge maps a failed run with reason `internal_error` to 500.
- **An unexpected error in the HTTP handler, with the store available.** A catch-all in `App.handle` returns 500 `internal_error`, writes the request record (status 500, code `internal_error`), and logs `error_type` only.
- **A persistence failure** (the store is unavailable, or the write itself fails, e.g. a locked or corrupt database). Each recording step is attempted in its own `try`, and a failure to record never replaces the original response:
  - **The response:** `App.handle` still returns the generic 500 where the process can respond. The HTTP server adds a last catch-all that sends a bare 500, if the connection is still open.
  - **No durable record is guaranteed.** The run can stay `running` and the request record can be missing. Such a run is visible as `running` with no recent steps, which is the same signal a crashed process leaves, but nothing here closes it automatically.
  - **The log line:** a failure to record is logged as `error_type` with code `internal_error` when the log file is writable. If the log can't be written either, nothing is recorded.
  - **Not tested by fault injection** in the scenarios. One unit test makes the request-record insert raise, and checks that the response is still the generic 500.
- **Jobs.** An unknown exception during a job is a retryable failed attempt (code `internal_error`, plus `error_type`), up to the attempt limit, then the dead letter. `KeyReused` is not retryable (`key_reused`). A batch ticket whose run failed with `internal_error` is retried within the same limit.
- **The Ollama adapter.** Connection errors, `http.client.HTTPException`, and malformed responses (missing `message`, invalid JSON) become `Unavailable`, so the gateway's retry and fallback own them.

## Logs: a strict allowlist, enforced in code

`Trace.step()` takes a separate `log` dictionary. The stored step summary in `app.db` may still hold ids the scenarios assert on, such as citations and section ids. `logs.jsonl` gets only the `log` dictionary and the line's fixed fields. `Logger.log` refuses (raises on) any key outside the allowlist, and any value of the wrong form.

- **Allowed keys and forms:**
  - Fixed fields: `t`, `component`, `event`.
  - Ids generated by the system (tokens): `request_id`, `run_id`, `job_id`, `approval_id`, `conversation_id`, `worker`.
  - Opaque identity identifiers (tokens), taken from the trusted session (the authenticated token's directory entry) or from the job's trusted context, never from a request body or model output: `user`, `customer`. In this demo they are the directory's identifiers (e.g. `ana`, `org-acme`); a real system would log a pseudonymous id. Raw values a customer typed never enter the logs.
  - Vocabulary codes (must be in the vocabulary above): `status` (also an HTTP status integer), `reason`, `code`, `error`, `problem_codes` (a list).
  - Enums (tokens): `route`, `role`, `model`, `answered_by`, `prompt_version`, `index_version`, `tool_schema_version`, `tool`, `workload`, `offer_outcome`, `endpoint` (a route template such as `POST /approvals/{id}`, or `unmatched`), `method`, `error_type`, `detail_mode`.
  - Numbers: `attempt`, `http_status`, `input_tokens`, `output_tokens`, `elapsed_s`, `duration_s`, `deadline_s`, `count`, `sections_count`, `citations_count`, `args_count`.
  - Hashes: `args_sha256_12`, `text_sha256_12`.
  - Booleans: `ok`, `duplicate`, `replayed`.
- **A token** is a string of at most 64 characters from `[A-Za-z0-9_.:/{}-]`.
- **Not allowed in logs:**
  - message text, model output, retrieved text;
  - tool arguments, which are logged only as `args_count` and `args_sha256_12`;
  - problem strings, citation ids, retrieved section ids, charge ids, invoice ids, amounts;
  - the raw request path;
  - exception messages.

## Part B: the answering model, and a reproducible procedure (M7 in part, M13)

- **The answering model.** The ledger gains a column `answered_by`: the model the provider reports. It is the alias for the scripted stand-in and `llama3.2:3b` for Ollama. It sits beside `model`, the route alias the gateway asked for. The registry wording stays as v1, documented.
- **Part B writes its replies itself.** `evaluate.py --provider ollama` writes each case's raw model outputs, final reply, route, status, reason and checks into `results/part-b-ollama.json`. No separate extraction step remains.
- **A checked-in wrapper, `python/part_b.sh`,** runs Part B:
  - it refuses to start if the shared lock exists;
  - it waits for 60 s with no client on port 11434;
  - it takes the lock atomically (`mkdir`), writing `owner.json`, and releases it on exit;
  - it records the server-log line count before and after the run, and writes the counts of `/api/chat`, `/api/generate`, `/api/tags` and `/api/version` lines in that window to `results/part-b-isolation.txt`.
- **The rerun.** Part B is rerun with the same 8 help-center questions after the new freeze. The new results replace v1's in `results/`; v1's stay in `results/v1/`. Whatever the replies are, they are reported as they are.
- **The interpretation stays narrow:**
  - eight help-center questions;
  - router and drafter calls only, not the agent, tool or approval loop, which ran only with the scripted model;
  - observations about `llama3.2:3b`, not a benchmark;
  - the 8-of-8 routing count can't tell a working router from one that always answers `help_center`.

## Data and code changes

- **Data.** `fixtures.json` gains scripted questions for the new scenarios. Nothing else in `data/` changes.
- **Code.**
  - `store.py`: the index; the ledger column.
  - `tools.py`: the offer table.
  - `orchestration.py`: the run outcomes for rows 2–5.
  - `service.py`: the catch-all, `finish_refund`, the hook, the error codes.
  - `jobs.py`: the hook inside its transactions; codes; L1's comment reworded.
  - `worker.py`: the finish transaction, the crash point, the catch-all, `KeyReused`.
  - `edge.py`: the catch-all, `approval_status`, the endpoint template in logs.
  - `observe.py`: the allowlist and guard; the docstring.
  - Every `Trace.step` call: an explicit safe `log` dictionary.
  - `providers.py`: the error mapping.
  - `gateway.py`: `answered_by`.
  - `evaluate.py`, `part_b.sh`: as above.
  - `scenarios.py`, `report.py`, `freeze.py` (adds this file and `*.sh`), and the tests.
- **Fresh databases.** Every scenario creates its own databases. The new index and column are created with `IF NOT EXISTS` and `ALTER TABLE` when missing. A directory from an earlier `edge.py serve` session that already holds two open approvals for one charge fails to create the index; the README will say to use a fresh directory.

## Predictions

**All 87 v1 checks are expected to pass unchanged.** Results that v1 read from step summaries keep the same values, read from the stored summaries.

**13 new scenarios:** E8a–E8e (5), E9a–E9c (3), E10a–E10c (3), F4a–F4b (2). `report.py` adds checks for each of the 13, on top of the 87.

- **E8a. Asked twice before a decision.** (`org-acme`; the second question is a scripted variant that offers CH-5502 again.)
  - Run 1: `pending_approval` with `apr-0001`, offer outcome `created`.
  - Run 2: `pending_approval`, reason `refund_already_requested`, `approval_id` `apr-0001`, `approval_status` `pending`, outcome `duplicate_pending`, a fixed reply.
  - Approvals 1. After approval and one worker pass: refunds 1.
- **E8b. Asked again after the refund was executed** (scripted to offer CH-5502 anyway): `held_for_review`, reason `refund_offer_refused`, outcome `refused_already_refunded`; approvals 1; refunds 1.
- **E8c. Rejected, then asked again:** the second run is `pending_approval`, outcome `created`, with `apr-0002`; approvals 2 (`apr-0001` rejected, `apr-0002` pending).
- **E8d. Approved (job not yet run), then asked again:** `answered`, reason `refund_already_approved`, `approval_status` `approved`, outcome `duplicate_approved`; approvals 1; execution jobs 1.
- **E8e. Execution failed (E7's dispute), then asked again:** `handed_over`, reason `refund_unresolved`, `approval_status` `execution_failed`, outcome `duplicate_unresolved`; approvals 1; refunds 0.
- **E9a. Crash inside the finish transaction** (`worker.finish.after_job_update`, design `key`):
  - The worker process exits 70. Job `running` (attempt 1), approval `approved`, refunds 1.
  - After the lease expires, a second worker: billing replays the first result. Job `succeeded` after 2 attempts, approval `executed`, refunds 1, billing refund calls 2.
- **E9b. Crash after the lease on every attempt (3):** the next lease dead-letters the job, `last_error` `lease_expired_on_last_attempt`; approval `execution_failed`; refunds 0.
- **E9c. Crash right after billing's commit, with `jobs.max_attempts` 1:**
  - After the lease expires, the next lease dead-letters the job. Approval `execution_failed`, refunds 1: the documented boundary.
  - `POST /jobs/{id}/requeue` returns 200. One worker pass: replayed, job `succeeded`, approval `executed`, refunds 1, billing refund calls 2.
- **E10a. An unscripted chat question:**
  - 500, `{"error": "internal_error"}`. The body contains neither the question, nor "KeyError", nor "no scripted output".
  - Run `failed` / `internal_error`. Request record: status 500, code `internal_error`.
  - A log line with `error_type` `KeyError`. The question appears 0 times in `logs.jsonl`.
- **E10b. An unscripted batch ticket:** dead letter after 3 attempts, `last_error` `internal_error`; 3 runs `failed` / `internal_error`.
- **E10c. Billing already holds `refund:apr-0001` for a different request** (CH-5501, seeded by the harness): after A2 and its approval (CH-5502), one worker pass: dead letter after 1 attempt, `last_error` `key_reused`; approval `execution_failed`; CH-5502 refunds 0.
- **F4a. A tool argument with personal-looking text:** the agent calls `get_refund_status` with `charge_id` "my card 4242 4242 4242 4242, call +1 555 0100", then ends with a final answer and no offer.
  - The tool refuses (`not_owned`); the run is `answered`.
  - "4242" appears 0 times in `logs.jsonl`, and at least once in the stored step detail (run detail `full`).
- **F4b. Every log line in every scenario directory of the run** passes the log guard's validation: 0 violations, and more than 0 lines checked.

**Negative control.** The two v1 changes, plus E8a expecting 2 approvals. It must report 3 failures and exit 1.

## Unit tests added

- the offer table (rows 1–6);
- the unique index as a backstop for a direct double insert;
- the finish transaction rolling back after an exception injected between its two updates;
- the dead-letter hook in `fail()` and in `lease()`, including a forced rollback after the hook;
- the edge catch-all, using an exception whose message contains a secret string: absent from the body, the request record and the logs;
- a persistence failure: the request-record insert made to raise. The response is still the generic 500, and the test records that no request row exists, as the bounded guarantee says;
- unknown worker exceptions retried, `KeyReused` not;
- codes, not messages, in `jobs.last_error`;
- the log guard refusing an unknown key, a non-token string, and a code outside the vocabulary (the reviewer's probe p6 as a test);
- Ollama error mapping (a mocked `urlopen` raising `RemoteDisconnected`, and a response without `message`);
- an unscripted question over real HTTP returning 500 instead of a dropped connection.

## The reviewer's probes, predicted on the new code

| Probe | Predicted result |
|---|---|
| p1 | 1 approval (the second run returns `apr-0001` as `duplicate_pending`), 1 refund |
| p3 | approval `execution_failed` |
| p4 | superseded by E9a (see the crash points above). Rerun unchanged, it still shows job `succeeded` and approval `approved`, because it calls `jobs.complete()` directly, outside `finish_refund`. The reviewer is asked to re-express it through the worker, which is E9a: both updates roll back, and the retry makes them consistent |
| p6 | model text in logs: `False` |
| p8 | 500 and a `failed` run |
| p9 | dead letter after 1 attempt, no crash loop |
| p2 (M1), p5 (M4), p7 (M11) | unchanged; documented as limitations |

## Runs

The same as `PROTOCOL.md`: a freeze, then three runs of `python run.py`, `compare.py`, `report.py`, and the negative control. Then the Part B rerun through `part_b.sh`. Then the same reviewer reruns its probes and checks the changed claims.
