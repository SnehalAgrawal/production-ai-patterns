"""What the stage can measure about itself, from its own records. Revisit conditions in `adr/` may name only these.

Each metric is computed from the store over a window ending now. Since stage 9, for one tenant.
"""

import json
from pathlib import Path

DAY = 86400.0
HERE = Path(__file__).resolve().parent

CATALOGUE = {
    "requests_over_60s": "requests in the last 30 days whose handler ran longer than 60 s (request records)",
    "repeated_question_share_7d": "share of chat requests in the last 7 days whose normalized question was asked "
                                  "before in that window (traces)",
    "hand_labelled_cases": "cases in the frozen evaluation set (eval_set.json)",
    "agent_handover_share_30d": "share of agent-loop runs in the last 30 days handed to a person (traces)",
    "eval_wrong_hit_cases": "evaluation cases labelled as pairs a cache must not confuse (eval_set.json)",
    "eval_cases_with_difficulty": "evaluation cases labelled easy or hard (eval_set.json)",
    "bulk_backlog_age_p95_min": "95th percentile, over import messages created in the last 7 days, of minutes from "
                               "submission to completion, counting unfinished ones up to now (messages)",
    "chat_bulk_overlap_minutes": "minutes in the last 7 days with both a chat call and a bulk call (ledger)",
    "provider_overloaded_minutes_30d": "minutes in the last 30 days in which the provider answered \"overloaded\" "
                                       "(ledger)",
    "approval_wait_p95_hours": "95th percentile of how long approvals created in the last 30 days waited for a "
                               "decision, counting open ones up to now (approvals)",
}


def compute(store, tenant):
    now = store.now()
    over = store.db.execute("SELECT COUNT(*) FROM requests WHERE tenant = ? AND at >= ? AND elapsed > 60",
                            (tenant, now - 30 * DAY)).fetchone()[0]
    shas = [r[0] for r in store.db.execute("SELECT question_sha FROM traces WHERE tenant = ? AND at >= ? ORDER BY at",
                                           (tenant, now - 7 * DAY)).fetchall()]
    seen, repeats = set(), 0
    for sha in shas:
        repeats += sha in seen
        seen.add(sha)
    agent_runs = handovers = 0
    for spans, outcome in store.db.execute("SELECT spans, outcome FROM traces WHERE tenant = ? AND at >= ?",
                                         (tenant, now - 30 * DAY)):
        if any(sp.get("name") == "route" and sp.get("route") == "billing_open" for sp in json.loads(spans)):
            agent_runs += 1
            handovers += outcome == "handed_over"
    waits = sorted(((decided or now) - created) / 3600 for created, decided in store.db.execute(
        "SELECT created_at, decided_at FROM approvals WHERE tenant = ? AND created_at >= ?", (tenant, now - 30 * DAY)))
    p95 = waits[min(len(waits) - 1, int(0.95 * len(waits)))] if waits else 0.0
    ages = sorted(((done or now) - created) / 60 for created, done in store.db.execute(
        "SELECT created_at, done_at FROM messages WHERE tenant = ? AND created_at >= ?", (tenant, now - 7 * DAY)))
    backlog = ages[min(len(ages) - 1, int(0.95 * len(ages)))] if ages else 0.0
    minutes = {}
    for at, workload in store.db.execute("SELECT at, workload FROM ledger WHERE tenant = ? AND at >= ?", (tenant, now - 7 * DAY)):
        minutes.setdefault(int(at // 60), set()).add(workload)
    overlap = sum(1 for kinds in minutes.values() if {"chat", "bulk"} <= kinds)
    overloaded = len({int(at // 60) for (at,) in store.db.execute(
        "SELECT at FROM ledger WHERE tenant = ? AND outcome = 'Overloaded' AND at >= ?", (tenant, now - 30 * DAY))})
    cases = json.loads((HERE / "eval_set.json").read_text())["cases"]
    labelled = len(cases)
    return {"requests_over_60s": over,
            "repeated_question_share_7d": round(repeats / len(shas), 4) if shas else 0.0,
            "hand_labelled_cases": labelled,
            "agent_handover_share_30d": round(handovers / agent_runs, 4) if agent_runs else 0.0,
            "approval_wait_p95_hours": round(p95, 4),
            "eval_wrong_hit_cases": sum(1 for c in cases if "cache_pair" in c),
            "provider_overloaded_minutes_30d": overloaded,
            "eval_cases_with_difficulty": sum(1 for c in cases if "difficulty" in c),
            "bulk_backlog_age_p95_min": round(backlog, 4),
            "chat_bulk_overlap_minutes": overlap}
