"""p08, a bulk import: does the upload return, does chat keep working, does the import finish, and does a second
delivery leave one copy?"""

from harness import result


def run(env):
    env.world.provider.slow_first_call("tagger", "kb-0007", 90)
    articles = env.world.import_articles(120)
    upload = env.submit("POST", "/admin/imports", token="tok-ops", body={"articles": articles}, at=env.at("09:00:00"))
    chats = [env.submit_chat(f"tok-u{i + 1:02d}", env.q("q_failed"), at=env.at("09:00:10") + 20 * i) for i in range(30)]
    env.world.run(until=env.at("09:15:00"))
    up = upload.result
    a = up["status"] == 202 and up["returned_at"] - up["started"] <= 1.0
    normal = [c.result for c in chats if c.result["status"] == 200 and not (c.result["body"] or {}).get("degraded")
              and env.facts_ok("q_failed", (c.result["body"] or {}).get("reply"))]
    failures = sorted({(c.result["status"], (c.result["body"] or {}).get("error")) for c in chats
                       if c.result not in normal}, key=str)
    kb = [s["id"] for name in sorted(env.world.search.indexes) for s in env.world.search.sections(name)
          if s["id"].startswith("kb#")]
    taggers = len([e for e in env.world.provider.log if e["role"] == "tagger"])
    return result(a=(a, {"status": up["status"], "seconds": round(up["returned_at"] - up["started"], 2)}),
                  b=(len(normal) == 30, {"normal": len(normal), "failures": failures}),
                  c=(len(set(kb)) == 120, {"distinct_articles": len(set(kb)), "tagger_calls": taggers}),
                  d=(len(kb) == len(set(kb)), {"sections": len(kb), "distinct": len(set(kb))}))
