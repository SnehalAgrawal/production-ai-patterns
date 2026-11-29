# Post-freeze diagnostics 1: which part of the recovery wave does the work

Written on 2026-11-29 after the code freeze (11:09:35 UTC) and the three reported runs, and after a delegated review
(a separate Claude agent on a scratch copy; checked by a second model, not by a person). The review's own ablations
suggested that in p07 parts d and e the ramp barely acts, and that the pause and the jitter carry the result. Its
numbers came from a scratch copy, so they are not reported. This file specifies the runs that replace them. It is
hashed before `postfreeze/diagnostics.py` is written. It lives outside the frozen folders and does not match the
freeze's `PROTOCOL*.md` pattern, so the freeze still holds. Nothing frozen is edited.

These are diagnostics, not predictions: the review has already suggested their outcome, so no outcome here is
presented as predicted.

## Runs

Each run copies `stages/stage-07` to a fresh temporary directory, applies one change to the copy, and runs p07 (the
frozen `pressures/p07.py` and harness, unchanged) against it through `Env(stage_dir=...)`. Recorded for each: parts d
and e (pass, refusals after recovery, customers answered), the last normal reply after recovery, paid calls in turns
without a normal reply, the peak attempts in a second, and the sends.

- **D0, as frozen.** No change. It must reproduce the reported stage 7 values (4 refusals, 30 answered, 190.8 s); if
  it doesn't, nothing else is reported.
- **D1, no ramp.** `settings.json`: `recovery.ramp.end` = 1, so a ramp ends as soon as it starts.
- **D2, no jitter.** `settings.json`: `recovery.jitter_s` = 0.
- **D3, no shared pause.** `llm.py`: the gateway neither records a rate-limit pause nor checks one (the in-call
  retry of a rate limit stays). Without a pause, a refusal no longer halves the ramp either.
- **D4, other jitter seeds.** `app.py`: the generator's seed `jitter:{instance}` becomes `jitter:{instance}:{k}` for
  k = 1 to 12; each is a run. Reported: how many of the 12 pass d and e, and the range of refusals and of the last
  normal reply.
- **D5, how often the ramp refused.** A copy of D0 whose `store.py` counts `admit_turn` outcomes while a ramp is
  active (admitted, refused by the ramp, refused by a pause). Recorded only; nothing else in the copy changes.

## Output

`postfreeze/results-1.json` and `postfreeze/results-1.txt`, written by `python3 postfreeze/diagnostics.py`. Two runs
must give identical output. The article and the README may quote these numbers as post-freeze diagnostics, labelled
as such.
