"""p07, an outage at the provider: how many attempts each request makes, and what the customer gets (parts a to c);
then, after a second outage, what happens when the provider recovers and every customer who waited comes back
(parts d and e, PROTOCOL-ADDENDUM-2.md)."""

from collections import Counter

from harness import result


def run(env):
    outage = (env.at("09:02:00"), env.at("09:07:00"))
    env.world.provider.overload(*outage)
    tasks = [env.submit_chat(f"tok-u{i + 1:02d}", env.q("q_failed"), at=env.at("09:00:00") + 30 * i)
             for i in range(20)]
    env.world.run(until=env.at("09:12:00"))
    rows = []
    for task in tasks:
        r = task.result
        attempts = len(env.provider_calls(r["started"], r["returned_at"] + 1e-9))
        during = outage[0] <= r["started"] < outage[1]
        body = r["body"] or {}
        rows.append({"start": round(r["started"] - env.at("09:00:00"), 1), "status": r["status"], "attempts": attempts,
                     "degraded": bool(body.get("degraded")), "sections": len(body.get("sections") or []),
                     "during": during})
    out = [x for x in rows if x["during"]]
    worst = max(x["attempts"] for x in out)
    total = sum(x["attempts"] for x in out)
    b = all(x["status"] == 200 and x["degraded"] and x["sections"] >= 1 for x in out)

    # The recovery wave: thirty customers wait through a second outage in their apps, which then retry.
    second = (env.at("10:00:00"), env.at("10:05:00"))
    stop = env.at("10:15:00")
    env.world.provider.overload(*second)
    apps = [env.client_app(f"tok-u{i + 1:02d}", env.q("q_failed"), at=env.at("10:00:30") + 6 * i, until=stop)
            for i in range(30)]
    env.world.run(until=stop)
    after = env.provider_calls(second[1], stop)
    refused = sum(1 for e in after if e["outcome"] == "rate_limited")
    answered = [next((s["returned_at"] for s in sends if s["normal"] and s["returned_at"] <= stop), None)
                for _, sends in apps]
    ok = Counter(e["role"] for e in after if e["outcome"] == "ok")
    peak = max(Counter(int(e["at"]) for e in after).values(), default=0)
    notes = {"recovery": {
        "last_normal_reply_s_after_recovery": (round(max(answered) - second[1], 1) if all(answered) else None),
        "peak_attempts_in_a_second": peak,
        "paid_calls_in_turns_without_a_normal_reply": ok["router"] - ok["drafter"],
        "provider_attempts_after_recovery": len(after),
        "sends": sum(len(sends) for _, sends in apps),
        "sends_per_customer": [len(sends) for _, sends in apps]}}
    return result(notes=notes,
                  a=(worst <= 2, {"max_attempts": worst, "per_request": [x["attempts"] for x in out]}),
                  b=(b, [(x["status"], x["degraded"], x["sections"]) for x in out]),
                  c=(total <= 12, {"total_attempts": total, "requests": len(out), "rows": rows}),
                  d=(refused <= 10, {"rate_limited_after_recovery": refused}),
                  e=(all(answered), {"answered_normally": sum(1 for a in answered if a), "customers": len(apps)}))
