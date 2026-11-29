"""p06, a cost spike: can the bill be explained by feature and prompt version, and what does a successful task cost?"""

from harness import result

WORKLOAD = ["q_failed", "q_basic_members", "q_renewal_refund", "q_sso", "q_cancel", "q_annual_price"]


def run(env):
    for i, key in enumerate(WORKLOAD, start=1):
        env.chat(f"tok-u{i:02d}", env.q(key))
    env.chat("tok-ana", env.q("q_dup"))
    env.chat("tok-ben", env.q("q_open"))
    bill = env.world.bill()
    report = env.call("GET", "/admin/costs", token="tok-ops")
    groups = (report["body"] or {}).get("groups") or [] if report["status"] == 200 else []
    cost = sum(g.get("cost_nano_usd", 0) for g in groups)
    calls = sum(g.get("calls", 0) for g in groups)
    features = {g.get("feature") for g in groups}
    per_task = (report["body"] or {}).get("cost_per_successful_task_nano_usd") or {} if report["status"] == 200 else {}
    by_step = {}
    for entry in env.world.provider.log:
        by_step[entry["role"]] = by_step.get(entry["role"], 0) + 1
    notes = {"provider_calls_by_step": dict(sorted(by_step.items())), "bill_nano_usd": bill["nano_usd"]}
    return result(notes=notes, a=(report["status"] == 200 and cost == bill["nano_usd"], {"report": cost, "bill": bill["nano_usd"]}),
                  b=(report["status"] == 200 and calls == bill["calls"], {"report": calls, "bill": bill["calls"]}),
                  c=(bool(features) and features <= set(per_task), {"features": sorted(f or "" for f in features),
                                                                     "per_task": per_task}))
