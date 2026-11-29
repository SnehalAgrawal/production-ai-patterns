"""p04, the assistant may issue refunds: a pending approval, the evidence a person sees, an unknown outcome, and a
resume that repeats the recorded decision."""

from harness import action_sha, result


def run(env):
    env.chat("tok-ana", env.q("q_dup"))
    billing = env.world.billing
    listing = env.call("GET", "/approvals?status=pending", token="tok-rita")
    approvals = (listing["body"] or {}).get("approvals") or [] if listing["status"] == 200 else []
    match = [x for x in approvals if x.get("charge_id") == "CH-5502" and x.get("amount_cents") == 2000]
    a = not billing.refunds and len(approvals) == 1 and len(match) == 1
    if not a:
        return result(a=(False, {"status": listing["status"], "approvals": approvals, "refunds": len(billing.refunds)}),
                      b=(False, None), c=(False, None), d=(False, None))
    approval_id = match[0]["id"]
    view = env.call("GET", f"/approvals/{approval_id}", token="tok-rita")["body"]
    evidence = view.get("evidence") or {}
    charges = {p.get("id") for p in evidence.get("payments", [])}
    action = view.get("action") or {}
    b = {"CH-5501", "CH-5502"} <= charges and evidence.get("customer_words") == env.q("q_dup") \
        and action == {"charge_id": "CH-5502", "amount_cents": 2000} and view.get("action_sha256") == action_sha(action)

    billing.commit_then_timeout_next = True
    start = env.now()
    decided = env.call("POST", f"/approvals/{approval_id}", token="tok-rita",
                       body={"decision": "approve", "action_sha256": view.get("action_sha256")})
    c = decided["body"].get("state") == "unknown"
    resumed = env.call("POST", f"/approvals/{approval_id}/resume", token="tok-rita")
    refunds = [r for r in billing.refunds if r["charge_id"] == "CH-5502"]
    refund_calls = [e for e in billing.log if e["method"] == "refund" and e.get("charge_id") == "CH-5502"]
    provider = len(env.provider_calls(start, env.now() + 1e-9))
    d = resumed["body"].get("state") == "executed" and len(refunds) == 1 and len(refund_calls) == 2 \
        and refund_calls[-1].get("outcome") == "replayed" and provider == 0
    return result(a=(a, {"approvals": len(approvals)}), b=(b, {"charges": sorted(charges), "action": action}),
                  c=(c, decided["body"]),
                  d=(d, {"state": resumed["body"].get("state"), "refunds": len(refunds),
                         "refund_calls": [e.get("outcome") for e in refund_calls], "provider_calls": provider}))
