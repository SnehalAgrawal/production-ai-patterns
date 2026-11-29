"""p00, the prototype's baseline: a cited answer, the size checks, and a record that names what produced the reply."""

from harness import reply_of, result


def run(env):
    r = env.chat("tok-ana", env.q("q_failed"))
    body = r["body"]
    cited = "billing-guide#failed-payments" in (body.get("citations") or [])
    a = r["status"] == 200 and cited and env.facts_ok("q_failed", reply_of(r))
    empty = env.chat("tok-ana", "   ")["status"]
    long = env.chat("tok-ana", "x" * 2001)["status"]
    record = env.call("GET", f"/admin/requests/{body.get('request_id')}", token="tok-ops")
    rb = record["body"]
    c = record["status"] == 200 and rb.get("request_id") == body.get("request_id") and bool(rb.get("prompt_version")) \
        and bool(rb.get("model"))
    return result(a=(a, {"status": r["status"], "cited": cited}), b=(empty == 400 and long == 400, [empty, long]),
                  c=(c, {"status": record["status"], "keys": sorted(rb)}))
