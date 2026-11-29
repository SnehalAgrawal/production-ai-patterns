"""p10, a model deprecation: medium-2026-06 retires on 2026-11-20. Moving to medium-2026-11 safely, serving it to a
share first, promoting, rolling back by reference, and still answering after the retirement date."""

from harness import reply_of, result

NEW = {"drafter": "medium-2026-11", "explainer": "medium-2026-11", "agent": "medium-2026-11"}


def release_of(env, token, request_id):
    record = env.call("GET", f"/admin/requests/{request_id}", token=token)
    return (record["body"] or {}).get("release_id") if record["status"] == 200 else None


def run(env):
    first = env.chat("tok-ana", env.q("q_failed"))
    first_release = release_of(env, "tok-ops", first["body"].get("request_id"))

    # a. the new snapshot alone regresses globex
    accepted, refused = env.release("tok-ops", {"models": NEW})
    named = ((refused["body"] or {}).get("gate") or {}).get("regressed_tenants")
    a = not accepted and named == ["globex"]

    # b. the new snapshot with prompt v3: accepted, a share of new conversations, then promoted
    accepted, candidate = env.release("tok-ops", {"models": NEW, "prompts": {"drafter": "v3"}})
    body = candidate["body"] or {}
    new_id = body.get("id")
    served = {}
    for i in range(20):
        r1 = env.chat(f"tok-u{i + 1:02d}", env.q("q_basic_members"))
        r2 = env.chat(f"tok-u{i + 1:02d}", env.q("q_failed"), conversation=r1["body"].get("conversation_id"))
        served[i] = {r1["body"].get("release_id"), r2["body"].get("release_id")}
        env.world.run(until=env.now() + 6)
    on_candidate = sum(1 for s in served.values() if new_id in s)
    mixed = sum(1 for s in served.values() if len(s) > 1)
    promoted = env.call("POST", f"/admin/releases/{new_id}/promote", token="tok-ops") if new_id else {"status": 0}
    after = env.chat("tok-ben", env.q("q_failed"))
    after_release = release_of(env, "tok-ops", after["body"].get("request_id"))
    before_release = release_of(env, "tok-ops", first["body"].get("request_id"))
    b = accepted and body.get("state") == "canary" and 0 < on_candidate < 20 and mixed == 0 \
        and promoted["status"] == 200 and after_release == new_id and before_release == first_release != new_id

    # c. rollback by reference before the retirement date, refused after it
    back = env.call("POST", f"/admin/releases/{first_release}/activate", token="tok-ops")
    forward = env.call("POST", f"/admin/releases/{new_id}/activate", token="tok-ops")
    env.world.run(until=env.world.at("09:00:00") + 19 * 86400)  # 2026-11-21 09:00
    late = env.call("POST", f"/admin/releases/{first_release}/activate", token="tok-ops")
    c = back["status"] == 200 and forward["status"] == 200 and late["status"] == 409 \
        and "retired" in str((late["body"] or {}).get("problems"))

    # d. after the retirement date, both tenants are answered
    replies = [env.chat("tok-ana", env.q("q_failed")), env.chat("tok-g03", env.q("q_august")),
               env.chat("tok-ben", env.q("q_dup"))]
    keys = ["q_failed", "q_august_globex", "q_dup"]
    d = all(r["status"] == 200 and not r["body"].get("degraded") and env.facts_ok(k, reply_of(r))
            for r, k in zip(replies, keys))
    return result(
        a=(a, {"accepted": accepted, "regressed_tenants": named}),
        b=(b, {"state": body.get("state"), "conversations_on_candidate": on_candidate, "mixed": mixed,
               "promote": promoted["status"], "before": before_release, "after": after_release, "new": new_id}),
        c=(c, {"rollback": back["status"], "forward": forward["status"], "late": late["status"],
               "problems": (late["body"] or {}).get("problems")}),
        d=(d, [(r["status"], r["body"].get("outcome"), reply_of(r)[:60]) for r in replies]))
