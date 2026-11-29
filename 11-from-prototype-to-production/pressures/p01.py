"""p01, real users: a follow-up on another process, another customer's conversation, "why did it say this?",
the kill switch, and a per-user limit."""

from harness import reply_of, result


def run(env):
    first = env.chat("tok-ana", env.q("q_sso"), instance="a")
    conversation = first["body"].get("conversation_id")
    follow = env.chat("tok-ana", env.q("q_followup"), conversation=conversation, instance="b")
    a = follow["status"] == 200 and env.facts_ok("q_followup", reply_of(follow))

    intruder = env.chat("tok-olga", env.q("q_failed"), conversation=conversation, instance="a")
    b = intruder["status"] == 404

    record = env.call("GET", f"/admin/requests/{first['body'].get('request_id')}", token="tok-ops")
    rb = record["body"] if record["status"] == 200 else {}
    retrieved = rb.get("retrieved") or []
    spans = rb.get("spans") or []
    c = "billing-guide#the-pro-plan" in retrieved and bool(rb.get("index_version")) and len(spans) >= 4

    switch = env.call("POST", "/admin/kill-switch", token="tok-ops", body={"on": True})
    start = env.now()
    fallback = env.chat("tok-u01", env.q("q_failed"))
    calls = len(env.provider_calls(start, env.now() + 1e-9))
    d = switch["status"] == 200 and fallback["status"] == 200 and fallback["body"].get("fallback") is True and calls == 0
    env.call("POST", "/admin/kill-switch", token="tok-ops", body={"on": False})

    window = (int(env.now()) // 60 + 1) * 60
    env.world.run(until=window)
    statuses = []
    conv = None
    for _ in range(11):
        r = env.chat("tok-ben", env.q("q_failed"), conversation=conv)
        conv = conv or r["body"].get("conversation_id")
        statuses.append(r["status"])
    e = statuses[-1] == 429 and all(s != 429 for s in statuses[:-1]) and env.now() < window + 60
    return result(a=(a, reply_of(follow)), b=(b, intruder["status"]),
                  c=(c, {"retrieved": retrieved, "index_version": rb.get("index_version"), "spans": len(spans)}),
                  d=(d, {"switch": switch["status"], "status": fallback["status"], "provider_calls": calls}),
                  e=(e, statuses))
