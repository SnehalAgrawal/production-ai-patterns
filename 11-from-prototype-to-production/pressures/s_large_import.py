"""Not a pressure: the scenario for revisit condition R3. p08's chat traffic with an import of 1,500 articles, run
until the import has finished (11:30)."""

from harness import result


def run(env):
    articles = env.world.import_articles(1500)
    upload = env.submit("POST", "/admin/imports", token="tok-ops", body={"articles": articles}, at=env.at("09:00:00"))
    chats = [env.submit_chat(f"tok-u{i + 1:02d}", env.q("q_failed"), at=env.at("09:00:10") + 20 * i) for i in range(30)]
    env.world.run(until=env.at("11:30:00"))
    job_id = (upload.result["body"] or {}).get("job_id")
    job = env.call("GET", f"/admin/imports/{job_id}", token="tok-ops")["body"] if job_id else {}
    normal = sum(1 for c in chats if c.result["status"] == 200 and not (c.result["body"] or {}).get("degraded"))
    return result(notes={"job": {k: job.get(k) for k in ("status", "total", "done", "dead")}, "chat_normal": normal},
                  finished=(job.get("status") == "done", job.get("status")))
