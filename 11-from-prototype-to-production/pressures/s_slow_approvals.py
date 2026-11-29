"""Not a pressure: the scenario for revisit condition R5. An approval waits three days for its decision."""

from harness import action_sha, result


def run(env):
    env.chat("tok-ana", env.q("q_dup"))
    env.world.run(until=env.now() + 3 * 86400)
    listing = env.call("GET", "/approvals?status=pending", token="tok-rita")
    approvals = (listing["body"] or {}).get("approvals") or [] if listing["status"] == 200 else []
    decided = None
    if approvals:
        decided = env.call("POST", f"/approvals/{approvals[0]['id']}", token="tok-rita",
                           body={"decision": "approve",
                                 "action_sha256": action_sha({"charge_id": "CH-5502", "amount_cents": 2000})})
    return result(decided=(bool(decided) and decided["status"] in (200, 202), decided and decided["status"]))
