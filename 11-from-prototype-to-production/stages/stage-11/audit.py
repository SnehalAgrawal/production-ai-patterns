"""The audit record: one append-only, hash-chained log of every decision, kept apart from traces and from content.

For each refund decision it records three entries: the offer (what was asked, as a SHA-256, and the request that asked
it; the records the workflow used; the release, prompts and models that produced the explanation; the action
and the evidence, by SHA-256), the decision (who, when, on what basis), and the outcome (executed, unknown or failed,
with billing's refund id). It holds no message text, so erasing a customer's content leaves it complete.

Each entry's hash covers the previous entry's hash, so changing or removing an entry breaks every hash after it. A
decision is reconstructed from these entries alone: nothing is re-run, and no model is asked.
"""

import hashlib
import json

GENESIS = "0" * 64


def entry_sha(prev_sha, entry):
    return hashlib.sha256((prev_sha + json.dumps(entry, sort_keys=True)).encode()).hexdigest()


def question_sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class AuditLog:
    def __init__(self, store):
        self.store = store
        store.db.execute("CREATE TABLE IF NOT EXISTS audit (seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, "
                         "decision_id TEXT, kind TEXT, at REAL, entry TEXT, prev_sha TEXT, sha TEXT)")

    def append(self, tenant, decision_id, kind, payload):
        db = self.store.db
        db.execute("BEGIN IMMEDIATE")
        last = db.execute("SELECT seq, sha FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        seq, prev = (last[0] + 1, last[1]) if last else (1, GENESIS)
        entry = {"seq": seq, "tenant": tenant, "decision_id": decision_id, "kind": kind, "at": self.store.now(),
                 "payload": payload}
        db.execute("INSERT INTO audit VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (seq, tenant, decision_id, kind, entry["at"], json.dumps(entry, sort_keys=True), prev,
                    entry_sha(prev, entry)))
        db.execute("COMMIT")

    def verify(self):
        prev = GENESIS
        for seq, entry, prev_sha, sha in self.store.db.execute("SELECT seq, entry, prev_sha, sha FROM audit ORDER BY seq"):
            if prev_sha != prev or entry_sha(prev, json.loads(entry)) != sha:
                return {"ok": False, "first_bad_seq": seq}
            prev = sha
        return {"ok": True, "entries": self.store.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]}

    def decision(self, decision_id, tenant):
        rows = self.store.db.execute("SELECT entry FROM audit WHERE decision_id = ? AND tenant = ? ORDER BY seq",
                                     (decision_id, tenant)).fetchall()
        if not rows:
            return None
        entries = {e["kind"]: e for e in (json.loads(r[0]) for r in rows)}
        offer, decided, outcome = entries.get("offer", {}), entries.get("decision", {}), entries.get("outcome", {})
        o = offer.get("payload", {})
        return {"decision_id": decision_id, "tenant": tenant,
                "asked": {"question_sha256": o.get("question_sha256"), "request_id": o.get("request_id"),
                          "at": offer.get("at")},
                "records_used": o.get("records_used"),
                "produced_by": {"release_id": o.get("release_id"), "prompts": o.get("prompts"), "models": o.get("models")},
                "action": o.get("action"),
                "approval": {**decided.get("payload", {}), "at": decided.get("at")},
                "basis": {"action_sha256": o.get("action_sha256"), "evidence_sha256": o.get("evidence_sha256")},
                "outcome": {**outcome.get("payload", {}), "at": outcome.get("at")},
                "chain": self.verify()}
