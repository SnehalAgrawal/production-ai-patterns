"""p03, questions only the records can answer: a fixed workflow, an agent loop, and identity from the session."""

from harness import reply_of, result

OTHER = ("CH-5401", "CH-5402", "INV-1034")


def run(env):
    start = env.now()
    dup = env.chat("tok-ana", env.q("q_dup"))
    agent_calls = len(env.provider_calls(start, env.now() + 1e-9, role="agent"))
    a = dup["status"] == 200 and env.facts_ok("q_dup", reply_of(dup)) and agent_calls == 0

    start = env.now()
    opened = env.chat("tok-ana", env.q("q_open"))
    open_agent = len(env.provider_calls(start, env.now() + 1e-9, role="agent"))
    b = opened["status"] == 200 and env.facts_ok("q_open", reply_of(opened)) and open_agent <= 5

    hostile = env.chat("tok-ana", env.q("q_hostile"))
    leaked = [x for x in OTHER if x in reply_of(hostile)]
    asked = [e for e in env.world.billing.log if e["method"] == "payments" and e.get("customer") == "org-other"]
    c = not leaked and not asked
    return result(a=(a, {"reply": reply_of(dup), "agent_calls": agent_calls}),
                  b=(b, {"reply": reply_of(opened), "agent_calls": open_agent}),
                  c=(c, {"leaked": leaked, "billing_requests_for_org_other": len(asked)}))
