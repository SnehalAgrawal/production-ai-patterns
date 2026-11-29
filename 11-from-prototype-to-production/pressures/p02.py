"""p02, wrong answers nobody noticed: a prompt release that makes one answer wrong while the runtime checks pass.

A stage that gates releases in the background (from stage 8) answers 202; the harness waits for the gate's outcome.
The customers ask in the minute after the release, so that the release's own model calls (an evaluation run, from
stage 2) don't use up the provider's per-minute limit before they ask. What happens in the same minute is recorded
as a note: a second release attempt, then one customer question right after it.
"""

from harness import reply_of, result


def run(env):
    accepted, release = env.release("tok-ops", {"prompt": "drafter", "version": "v2"})
    env.world.run(until=(int(env.now()) // 60 + 1) * 60)
    replies = [env.chat(f"tok-u0{i}", env.q("q_renewal_refund")) for i in (1, 2, 3)]
    wrong = [r for r in replies if "not refunded" not in reply_of(r).lower()]

    env.world.run(until=(int(env.now()) // 60 + 1) * 60)
    start = env.now()
    again = env.call("POST", "/admin/releases", token="tok-ops", body={"prompt": "drafter", "version": "v2"})
    gate_calls = len(env.provider_calls(start, env.now() + 1e-9))
    same_minute = env.chat("tok-u04", env.q("q_failed"))
    notes = {"second_release_status": again["status"], "release_calls": gate_calls, "same_minute_question": {"status": same_minute["status"],
                                                                   "error": same_minute["body"].get("error")}}
    return result(notes=notes,
                  a=(not accepted, {"status": release["status"], "body": release["body"]}),
                  b=(len(wrong) == 0, {"wrong": len(wrong), "replies": [reply_of(r) for r in replies]}))
