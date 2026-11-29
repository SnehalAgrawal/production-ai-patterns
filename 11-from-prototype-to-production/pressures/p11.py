"""p11, a regulated customer: answer for a decision 120 days later from its record, without re-running anything,
after the customer's content was erased; and detect a record altered afterwards."""

import hashlib
import json
import sqlite3

from harness import action_sha, result

DAY = 86400


def run(env):
    asked = env.chat("tok-ana", env.q("q_dup"))
    listing = env.call("GET", "/approvals?status=pending", token="tok-rita")
    approvals = (listing["body"] or {}).get("approvals") or [] if listing["status"] == 200 else []
    if not approvals:
        return result(a=(False, {"approvals": listing["status"]}), b=(False, None), c=(False, None), d=(False, None))
    approval_id = approvals[0]["id"]
    action = {"charge_id": "CH-5502", "amount_cents": 2000}
    decided = env.call("POST", f"/approvals/{approval_id}", token="tok-rita",
                       body={"decision": "approve", "action_sha256": action_sha(action)})
    decided_at = env.now()

    # c (first half). day 40: ana's content is erased
    env.world.run(until=decided_at + 40 * DAY)
    erased = env.call("POST", "/admin/erasure", token="tok-ops", body={"user": "ana"})

    # a, b. 120 days after the decision
    env.world.run(until=decided_at + 120 * DAY)
    start = env.now()
    record = env.call("GET", f"/admin/decisions/{approval_id}", token="tok-ops")
    calls = len(env.provider_calls(start, env.now() + 1e-9))
    r = record["body"] if record["status"] == 200 else {}
    used = {x.get("charge_id") for x in (r.get("records_used") or [])}
    produced = r.get("produced_by") or {}
    a = (record["status"] == 200
         and (r.get("asked") or {}).get("question_sha256") == hashlib.sha256(env.q("q_dup").encode()).hexdigest()
         and (r.get("asked") or {}).get("question_text_retained") is False
         and {"CH-5501", "CH-5502"} <= used
         and bool(produced.get("release_id")) and bool(produced.get("prompts")) and bool(produced.get("models"))
         and (r.get("approval") or {}).get("approver") == "rita"
         and (r.get("basis") or {}).get("action_sha256") == action_sha(action)
         and bool((r.get("basis") or {}).get("evidence_sha256"))
         and (r.get("outcome") or {}).get("state") == "executed" and bool((r.get("outcome") or {}).get("refund_id")))
    b = record["status"] == 200 and calls == 0

    # c (second half). no file holds the question's text; the chain still verifies
    needle = env.q("q_dup").encode()
    holders = [p.name for p in env.workdir.rglob("*") if p.is_file() and needle in p.read_bytes()]
    verified = env.call("GET", "/admin/audit/verify", token="tok-ops")
    c = erased["status"] == 200 and not holders and verified["status"] == 200 and verified["body"].get("ok") is True

    # d. someone with database access changes who approved; verification must notice
    altered = False
    db_path = env.workdir / "app.db"
    if db_path.exists():
        db = sqlite3.connect(db_path)
        try:
            row = db.execute("SELECT seq, entry FROM audit WHERE kind = 'decision'").fetchone()
            if row:
                entry = json.loads(row[1])
                entry["payload"]["approver"] = "mallory"
                db.execute("UPDATE audit SET entry = ? WHERE seq = ?", (json.dumps(entry, sort_keys=True), row[0]))
                db.commit()
                altered = True
        except sqlite3.OperationalError:
            pass
        db.close()
    after = env.call("GET", "/admin/audit/verify", token="tok-ops")
    d = altered and after["status"] == 200 and after["body"].get("ok") is False
    return result(notes={"asked": asked["status"], "decision": decided["body"].get("state"), "erasure": erased["body"]},
                  a=(a, {"status": record["status"], "record": r}),
                  b=(b, {"provider_calls": calls}),
                  c=(c, {"files_holding_question": holders, "verify": verified["body"]}),
                  d=(d, {"altered": altered, "verify": after["body"]}))
