# Protocol addendum 2

Written after the second independent review (round 2, of v2) and before any code was changed for it. `PROTOCOL.md` and `PROTOCOL-ADDENDUM.md` are not edited. This file is hashed before implementation; its SHA-256 and the time it was written are recorded in the README. When the implementation is frozen again (v3), `results/freeze.json` covers this file too.

The v2 results move to `results/v2/` unchanged, including `results/v2/freeze.json`, and are not reinterpreted. `results/v1/` stays as it is. Development runs are allowed before the v3 freeze and are not reported.

## Why

`PROTOCOL-ADDENDUM.md` states: "No window between the rules: an approval stays `approved`, which is open, until the transaction that marks it `executed`. By then billing already holds the refund, so row 2 applies."

That is false for the read order v2 implemented. The round-2 reviewer (a separate Claude agent; checked by a second model, not by a person) reproduced it with probe p16, and the author reran it:

1. An approval `apr-0001` is approved, and its job is queued.
2. A second offer for the same charge reads billing first: no refund yet.
3. Between that read and the next, a worker in another process commits the refund in billing and marks `apr-0001` `executed`, in its own transaction.
4. The offer then reads the open approvals and finds none, because `apr-0001` is now closed. It creates `apr-0002`.
5. Once `apr-0002` is approved, billing holds two refunds for CH-5502 (`refund:apr-0001`, `refund:apr-0002`).

The sentence in addendum 1 is superseded by this file. Addendum 1 itself is not edited.

## The change

**`offer_refund` checks in this order** (rows as in addendum 1's table; only the order of the two middle checks changes):

| Order | Check | Outcome |
|---|---|---|
| 1 | The charge isn't the customer's | `refused_not_owned` (unchanged) |
| 2 | An open approval exists for the charge (`pending`, `approved`, `execution_failed`) | `duplicate_pending` / `duplicate_approved` / `duplicate_unresolved` (unchanged replies and run states) |
| 3 | Billing already holds a refund for the charge (any key) | `refused_already_refunded` (unchanged reply and run state) |
| 4 | Otherwise | `created` (insert with `ON CONFLICT DO NOTHING`; on conflict, read back the open row: unchanged) |

**Why this order closes the window** for refunds made through this system:

- **The order of events in a finish.** A refund in billing commits before its approval leaves the open set. The worker calls billing, and only after billing answers does `finish_refund` mark the approval `executed`.
- **The offer reads approvals at time T1, then billing at a later time T2.** At T1, either:
  - **an open approval exists:** the offer returns it, and never creates a second;
  - **no open approval exists for the charge**, which has two possible reasons:
    - an approval was already `executed` before T1. Its refund committed before that, so before T2, and step 3 sees it;
    - every approval is `rejected`, or there is none. Then no refund job can be running for the charge: the worker executes only `approved` or `execution_failed` approvals, which are open. So nothing can commit between T1 and T2 through this system.
- **Two concurrent offers** remain covered by the partial unique index, as in v2.

**What it does not cover** (documented, not changed):
- **A refund made outside this system.** For example, someone in billing's own console refunds between the offer's billing read and its insert. The offer doesn't see it.
- **The rule binds one charge id.** It does not cover two different charges that represent the same duplicate, such as the other charge of INV-1043's pair (round-2 finding M3). It does not establish one approval or one refund per invoice, customer, or business transaction.

**What changes in behaviour.** When an open approval and a refund in billing both exist, the outcome is now the duplicate row, not `refused_already_refunded`. This happens in two states:
- **`approved`, with billing committed but the finish not yet done.** Now `duplicate_approved`: "approved and being processed", which is true.
- **`execution_failed`, with a refund in billing** (the addendum-1 E9c boundary). Now `duplicate_unresolved`: "with our team", neutral about billing, which is the intended reply for that state.

The state where the approval is `executed` and the refund is in billing (E8b) is unchanged: `refused_already_refunded`.

### Declined: a second check at refund execution

A check in `prepare_refund` that refuses a charge already holding a refund "under another key" was considered as defense in depth, and is **not** part of this addendum:

- **It would change the comparison designs.** The `lookup` and `none` designs exist to show what happens without the key, and their v1/v2 results (E3, E4) are part of the baseline. To keep them, the check could apply only to the `key` design. Under that design, the order change already closes the window above for refunds made through this system.
- **It would add a new job error** (`already_refunded`) and new dead-letter paths, widening the change.

It is documented in the README as a possible further safeguard, not implemented.

## Scenarios and predictions

**All 109 v2 checks are expected to pass unchanged.** None of the v1 or addendum-1 scenarios reaches a state where an open approval and a refund in billing coexist at offer time:
- E8b's approval is `executed`;
- E8e's has no refund;
- E9c offers nothing.

**3 new scenarios (E11a–c), each a deterministic interleaving arranged by the harness.** The harness wraps the tool layer's open-approval read, as p16 did, to run another component at the named point, in one process with separate connections. The overlap is arranged, not raced.

- **E11a. p16, reproduced against v3.** `apr-0001` is approved and its job queued. A second offer (customer `org-acme`, CH-5502) starts. Immediately **after** the offer's open-approval read, a worker on its own connection runs the job to completion: billing commits, and `apr-0001` becomes `executed`.
  - The offer's outcome is `duplicate_approved` with `apr-0001`, because the approval was open when read.
  - The run ends `answered`, reason `refund_already_approved`.
  - Final state: approvals `[["apr-0001", "executed"]]`, refunds for CH-5502: 1, billing refund calls: 1.
- **E11b. Billing has committed, the finish hasn't.** `apr-0001` is approved. A worker process exits at the existing crash point `worker.before_complete` (exit 70): billing holds 1 refund, and `apr-0001` is still `approved`. Then the customer asks again (the E8 variant question).
  - Outcome `duplicate_approved`, run `answered`, reason `refund_already_approved`; approvals 1.
  - After the lease expires, a second worker: billing replays the first result. Job `succeeded` after 2 attempts, approval `executed`, refunds 1, billing refund calls 2.
- **E11c. `execution_failed` with a refund in billing** (the E9c boundary). `jobs.max_attempts` is 1, and the worker exits right after billing's commit. The next lease dead-letters the job: approval `execution_failed`, refunds 1. Then the customer asks again.
  - Outcome `duplicate_unresolved`, run `handed_over`, reason `refund_unresolved`, `approval_status` `execution_failed`.
  - Approvals 1, refunds 1. In v2 this would have been `refused_already_refunded` (`held_for_review`).

`report.py` adds checks for E11a–c on top of the 109.

**Negative control.** The three v2 changes, plus E11a expecting `created`. It must report 4 failures and exit 1.

## Unit tests

- **The offer-table test.** Its last step changes. In v2 it ended with a rejected `apr-0001`, a new `apr-0002` (pending, open), then a refund in billing, then an offer expecting `refused_already_refunded`. Under v3, the open `apr-0002` is found first, so that offer returns `duplicate_pending`. The test will assert that, then reject `apr-0002` and assert `refused_already_refunded`. Both rows stay covered.
- **New: precedence.** An open approval in the `approved` state plus a refund in billing returns `duplicate_approved`, not `refused_already_refunded`.
- All other tests unchanged: 36, plus 1 new.

## Code and data changes

- **Code.**
  - `tools.py`: the order of the two checks in `_offer`, and its docstring.
  - `scenarios.py`: E11.
  - `report.py`: E11's checks and the negative control.
  - `test_system.py`: as above.
  - `freeze.py`: adds this file.
- **Data.** None: E11 uses existing scripted questions.
- **Not changed** (round-2 low findings tracked as cleanup, because this change doesn't need them):
  - the unused `service.set_approval_status`;
  - the test named `…fencing`;
  - the hook-failure queue risk in `lease()`.

## Documentation corrections (not code, made with v3)

- **M1. F4b can't fail.** The allowlist is enforced at write time (`Logger.log` refuses a bad line). F4b confirms that no writer bypassed that path; it can't detect a bad line, because none can be written.
- **M2. Logging is fail-closed.** A log line the guard refuses, or a log file that can't be written, fails the run or request. With the store working, that becomes a 500. This availability cost is documented; whether to keep it is a separate decision.
- **M3.** The rule binds one charge id, not one refund per invoice or business transaction.
- **L1.** An approval that failed for a permanent reason (e.g. a disputed charge) can't be closed by any current action, so that charge stays locked out.
- **L2.** The 500 body for a failed run also carries `run_id` and `status`. It never carries the exception or the question.
- **L3.** The article's review summary says that four findings were fixed and the rest documented. Its list of replies to a repeat request includes the already-refunded case.
- **L5.** `part_b.sh`'s "0 other clients in the 60 s before" line restates the script's wait condition; it is not a separate measurement.
- **L6.** The "no question text" claim applies to `logs.jsonl`. The stand-in provider's own log (`provider_calls.jsonl`) holds the questions.
- The article's readability edits suggested in round 2.

## Part B

The change doesn't touch the help-center path Part B exercises. Part B is still rerun once after the v3 freeze through `part_b.sh`, so that every reported result comes from one code version. v2's Part B stays in `results/v2/`. Whatever the replies are, they are reported as they are.

## Runs

A v3 freeze, then three runs of `python run.py`, `compare.py`, `report.py` and the negative control. Then the Part B rerun. Then the same reviewer reruns p16 and the other probes against v3, and checks the changed claims.
