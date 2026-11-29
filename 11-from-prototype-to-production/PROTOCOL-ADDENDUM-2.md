# Protocol addendum 2: the recovery wave at stage 7

Written after Article #53 (high concurrency) settled its recommendation for recovering from an outage, and before
any code of this change existed. `PROTOCOL.md` (SHA-256 `b2fa46ae...`) and `PROTOCOL-ADDENDUM-1.md` (SHA-256
`1560d124...`) still hold and are not edited. Nothing has been frozen yet; development runs so far are not results.

## 1. Why stage 7 changes again

Stage 7 retries provider errors in one place, opens a breaker, and answers in a degraded mode while the provider is
down. It doesn't say what happens when the provider comes back. Every customer who saw a degraded answer and tries
again does so on a timer of their own app's choosing, and the system admits all of them at once. The article's stage
7 says: "when the provider recovers, every waiting client retries at once, which is where jitter and admission
control at the edge come in". Article #53's recommendation is to desynchronize the clients and limit how fast load
comes back: jitter on retries, honoring Retry-After, and ramping admitted work up gradually, growing while no
rate-limit refusal arrives and backing off on one.

This addendum adds that to stage 7 and to every later stage, and adds a pressure part that the stage 7 built under
`PROTOCOL.md` fails.

## 2. Additions to the world

- **A client app.** Customers reach the assistant through an app (the stand-in for the chat widget). When a turn is
  answered with 503, 429, or a degraded reply, the app sends the same message again: after the response's
  `retry_after_s` if it gives one, otherwise after a fixed 10 s. It stops when it gets a normal reply or a held one,
  after 60 sends, or at the scenario's end. The fixed 10 s is the stand-in's own rule, chosen for the demo, like the
  provider's rate limit. It lives in the harness, on the world's side: the system can't change it, only what it
  tells the app.
- Nothing else in the world changes. The provider keeps its fixed 60-second windows of 20 calls (aligned to clock
  minutes) and answers a call over the limit with a rate-limit error that says when the window resets.

## 3. The change to stage 7

| Part | What it does | Where |
|---|---|---|
| Honor the provider's Retry-After, system-wide | On a rate-limit error, the gateway writes a pause until the reset into the shared store. While it holds, a model call fails at once, without reaching the provider. The existing in-call retry stays: a rate limit is retried only if its reset comes before the caller's deadline | `llm.py`, `store.py` |
| A ramp after recovery | When a breaker closes after being open, or a pause ends, the edge admits at most *r* model-path chat turns per second, counted across instances in the shared store. *r* starts at 1, grows by 1 each second with no rate-limit refusal, halves (at least 1) on one, and the ramp ends at 10 | `edge.py`, `store.py`, `llm.py` |
| Admission at the edge | A turn not admitted (paused, or over the ramp) is answered in the degraded mode without a model call: the matching help-center sections, marked degraded | `edge.py`, `app.py`, `orchestration.py` |
| Jitter in what the app is told | Every degraded reply carries `retry_after_s`: the time left of the pause if one holds, otherwise 10 s, plus a jitter drawn uniformly from 0 to 10 s by a random generator seeded with the instance's name (deterministic runs) | `orchestration.py`, `app.py` |
| Settings | the ramp's start, step and end; the base wait and the jitter range | `settings.json` |
| A record | ADR-0007-A1, accepted: admission and jitter after an outage | `adr/` |

The same change is carried into stages 8 to 11, applied to each stage's own version of those files. From stage 9,
each tenant's interactive share already waits locally for the next window instead of reaching the provider; the
pause and the ramp come on top.

**A control.** The stage 7 built under `PROTOCOL.md` is kept unchanged as `controls/stage-07-before-recovery/`, so
that the new pressure part can be shown to fail without the change (the stage below, stage 6, already fails p07 for
other reasons). It is not a stage: it is excluded from the matrix, the brackets and the stage checks, and run only as
the control below.

## 4. The pressure

**p07, parts d and e.** p07's parts a to c are unchanged, and so is their scenario (09:00 to 09:12). Then, in the
same world: the provider answers every call with "overloaded" from 10:00:00 to 10:05:00. Thirty customers (u01 to
u30) each open a new conversation with q_failed, one every 6 s from 10:00:30 (the last at 10:03:24), each through the
client app. The scenario ends at 10:15:00.

d. After the provider recovers (10:05:00 to 10:15:00), the provider refuses at most 10 calls with a rate-limit
   error (counted in the provider's own log).
e. Every one of the 30 customers gets a normal reply (200, not degraded) by 10:15:00.

Recorded with every p07 run, not part of the pass: the time of the last normal reply; the provider's peak attempts in
any second after recovery; and the paid calls after recovery that belonged to a turn which ended without a normal
reply (a router call whose drafter call was then refused).

## 5. Predictions

**B1. The matrix.** A1 still holds with the new p07: p07 fails on stages 0 to 6 and passes on stages 7 to 11.

**B2. The control.** On `controls/stage-07-before-recovery/`, p07 parts a, b, c and e pass, and part d fails, with
more than 50 rate-limit refusals after recovery.

**B3. Stage 7 with the change.** At most 10 rate-limit refusals after recovery (part d), and every customer answered
normally by 10:15:00 (part e).

**B4. Not faster.** The change trades drain time for fewer refusals: the last normal reply on stage 7 comes no
earlier than on the control. Reported either way.

**B5. Fewer wasted calls.** Stage 7 makes fewer paid calls after recovery in turns that ended without a normal reply
than the control does.

**B6. Files whose code changes.** The change touches `edge.py`, `store.py`, `llm.py`, `app.py` and
`orchestration.py` at stage 7. `PROTOCOL.md` P8 is evaluated as written, on the final code. Its rows for `edge.py`
(predicted: stage 1) and `store.py` (predicted: 1, 4, 6, 8) are therefore expected to fail, because of this
addendum: the report says so next to each. A3 still holds (`llm.py` changes at 9 and 10, not 11), because stage 11's
`llm.py` gets the same change as stage 10's.

**B7. The rest still holds.** R1-control (ADR-0001-D1 on stage 7 after p07) is still not triggered: no request in
the longer p07 runs over 60 s. P3's counts are unchanged, since parts a to c and their scenario are unchanged.

**B8. Determinism.** Three runs give byte-identical results, the control included.

## 6. Checks

- `pressures/run.py` runs the control cell alongside the matrix; `report.py` checks B1 to B7; `compare.py` checks B8.
- A unit test drives the ramp through a refusal (halving), a quiet second (growth) and the end, and the pause through
  its reset.
- A negative control flips one of these predictions as well (B3's limit), and must still exit 1.

## 7. Documented, not built

- Admission control at the edge in #53's general form (a limit on work in progress, queue length or latency, not
  only after an outage), and per-client throttling inside the app.
- A recovery rule at the provider itself: the stand-in's limit doesn't change after an outage. Providers document
  that limits apply per organization; how fast a real provider takes load back is not published.
- Queued work released after an outage (#53's own scenario): at stage 7 nothing is queued; the queue arrives at
  stage 8, and its workers already take bulk work at the bulk lane's pace.
