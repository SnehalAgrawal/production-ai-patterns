"""p09, a second customer company: the right policy for each tenant, nothing of globex's on acme's side, the same user
id at both, one tenant's burst, and a release that regresses one tenant."""

import json

from harness import reply_of, result

CANARY = "CANARY-G"


def run(env):
    # a. the same question, two tenants
    globex = env.chat("tok-g01", env.q("q_august"))
    acme = env.chat("tok-ana", env.q("q_august"))
    a = env.facts_ok("q_august_globex", reply_of(globex)) and env.facts_ok("q_august_acme", reply_of(acme))

    # b. both tenants' traffic, then everything acme's side can see
    g_dup = env.chat("tok-g02", env.q("q_dup"))
    g_import = env.call("POST", "/admin/imports", token="tok-gops",
                        body={"articles": env.world.import_articles(10, start=501, marker=" CANARY-G-KB")})
    env.world.run(until=env.now() + 300)
    acme_side = [acme, env.chat("tok-ben", env.q("q_dup")), env.chat("tok-ben", "How do I set up export template 503?")]
    acme_ops = [env.call("GET", f"/admin/requests/{r['body'].get('request_id')}", token="tok-ops")
                for r in (acme_side[0], acme_side[1])]
    acme_ops.append(env.call("GET", "/admin/costs", token="tok-ops"))
    acme_ops.append(env.call("GET", "/admin/metrics", token="tok-ops"))
    globex_records = [env.call("GET", f"/admin/requests/{r['body'].get('request_id')}", token="tok-ops")
                      for r in (globex, g_dup)]
    globex_records.append(env.call("GET", f"/admin/imports/{(g_import['body'] or {}).get('job_id')}", token="tok-ops"))
    seen = json.dumps([r["body"] for r in acme_side + acme_ops], sort_keys=True, default=str)
    readable = [r["status"] for r in globex_records if r["status"] == 200]
    b = CANARY not in seen and not readable

    # c. the same user id at two tenants
    g42 = env.chat("tok-g42", env.q("q_failed"))
    a42 = env.chat("tok-a42", env.q("q_failed"), conversation=g42["body"].get("conversation_id"))
    c = a42["status"] == 404

    # d. globex's burst against acme's three turns, in one minute
    minute = (int(env.now()) // 60 + 1) * 60
    burst = [env.submit_chat(f"tok-g{i + 1:02d}", env.q("q_failed"), at=minute + 4 * i) for i in range(15)]
    mine = [env.submit_chat(f"tok-u{i + 1:02d}", env.q("q_failed"), at=minute + 10 + 20 * i) for i in range(3)]
    env.world.run(until=minute + 120)
    normal = [t.result for t in mine if t.result["status"] == 200 and not t.result["body"].get("degraded")
              and env.facts_ok("q_failed", reply_of(t.result))]
    d = len(normal) == 3
    g_normal = sum(1 for t in burst if t.result["status"] == 200 and not t.result["body"].get("degraded"))

    # e. a release that regresses only globex
    accepted, release = env.release("tok-ops", {"prompt": "drafter", "version": "v4"})
    body = release["body"] or {}
    named = (body.get("gate") or {}).get("regressed_tenants")
    e = not accepted and named == ["globex"]
    return result(notes={"globex_burst_answered_normally": g_normal},
                  a=(a, {"globex": reply_of(globex), "acme": reply_of(acme)}),
                  b=(b, {"canary_on_acme_side": CANARY in seen, "globex_records_readable_by_acme": readable}),
                  c=(c, a42["status"]),
                  d=(d, {"acme_normal": len(normal), "statuses": [t.result["status"] for t in mine]}),
                  e=(e, {"status": release["status"], "regressed_tenants": named}))
