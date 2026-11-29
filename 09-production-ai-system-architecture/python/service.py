"""The application service: conversations, the run's lifecycle, approvals and job submission.

It wires the components together; it holds no control flow of a run (orchestration does) and never talks
to billing or a provider directly.
"""

import hashlib
import json

from common import Deadline, crash_point, load_json
from gateway import Gateway, QuotaDeferred
from jobs import Jobs, LeaseLost
from observe import Logger, Trace, error_type
from orchestration import Orchestrator, Outcome, RunContext
from retrieval import Retrieval
from store import Store
from tools import TOOL_SCHEMA_VERSION, Tools

FIXED = {
    "held_for_review": "Thanks for your patience: a person from our team is checking this answer and will reply here.",
    "handed_over": "I can't answer this reliably right now. A person from our team will follow up here.",
}


class NotFound(Exception):
    pass


class Conflict(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class Service:
    def __init__(self, env, provider=None):
        self.env = env
        self.store = Store(env)
        self.logger = Logger(env)
        self.prompts = load_json("prompts.json")
        for role, versions in self.prompts.items():
            for version, text in versions.items():
                self.store.register(f"prompt:{role}", version, hashlib.sha256(text.encode()).hexdigest()[:12])
            self.store.active(f"prompt:{role}", default=env.settings["prompts_active"][role])
        self.retrieval = Retrieval(env, self.store)
        self.tools = Tools(env, self.store)
        self.gateway = Gateway(env, self.store, provider=provider)
        self.orchestrator = Orchestrator(env, self.store, self.gateway, self.retrieval, self.tools, self.prompts)
        self.jobs = Jobs(env, self.store, on_dead_letter=self._on_dead_letter)

    def trace(self, request_id, run_id=None):
        return Trace(self.env, self.store, self.logger, request_id, run_id)

    def set_active_prompt(self, role, version):
        self.store.set_active(f"prompt:{role}", version)

    # conversations ---------------------------------------------------------------------------------
    def _conversation(self, customer, conversation_id):
        if conversation_id is None:
            cid = self.store.next_id("conversation", "conv")
            self.store.db.execute("INSERT INTO conversations (id, customer, created_at) VALUES (?, ?, ?)",
                                  (cid, customer, self.env.clock.now()))
            return cid
        row = self.store.db.execute("SELECT customer FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None or row["customer"] != customer:
            raise NotFound("conversation_not_found")  # the same answer whether or not it exists
        return conversation_id

    def _messages(self, cid):
        return [dict(r) for r in self.store.db.execute(
            "SELECT role, text FROM messages WHERE conversation_id = ? ORDER BY seq", (cid,))]

    def _append(self, cid, role, text, run_id):
        seq = self.store.db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (cid,)).fetchone()[0] + 1
        self.store.db.execute("INSERT INTO messages (conversation_id, seq, role, text, run_id, at) VALUES (?, ?, ?, ?, ?, ?)",
                              (cid, seq, role, text, run_id, self.env.clock.now()))

    # one run ---------------------------------------------------------------------------------------
    def chat(self, customer, conversation_id, message, trace, workload="chat", job_id=None):
        """Run one question through orchestration. Returns a dict with the run's outcome."""
        cid = self._conversation(customer, conversation_id)
        n = self.env.settings["orchestration"]["history_messages"]
        history = [{"role": m["role"], "content": m["text"]} for m in self._messages(cid)][-n:]
        self._append(cid, "user", message.strip(), None)
        run_id = self.store.next_id("run", "run")
        trace.run_id = run_id
        prompts = {role: self.store.active(f"prompt:{role}") for role in self.prompts}
        deadline_s = self.env.settings["deadlines_s"][workload]
        self.store.create_run(run_id, request_id=trace.request_id, conversation_id=cid, job_id=job_id, customer=customer,
                              workload=workload, prompts=prompts, index_version=self.retrieval.version,
                              tool_schema_version=TOOL_SCHEMA_VERSION, deadline_s=deadline_s,
                              detail_mode=self.env.settings["run_detail"], started_at=self.env.clock.now())
        trace.step("service", "run_started", {"conversation_id": cid, "workload": workload, "prompts": prompts,
                                              "index_version": self.retrieval.version,
                                              "tool_schema_version": TOOL_SCHEMA_VERSION, "deadline_s": deadline_s},
                   log={"conversation_id": cid, "workload": workload, "index_version": self.retrieval.version,
                        "tool_schema_version": TOOL_SCHEMA_VERSION, "deadline_s": deadline_s,
                        "detail_mode": self.env.settings["run_detail"], "job_id": job_id})
        deadline = Deadline(self.env.clock, deadline_s, propagate=self.env.settings["deadline_propagation"])
        ctx = RunContext(run_id, customer, message.strip(), history, workload, deadline, trace, prompts)
        exc_type = None
        try:
            outcome = self.orchestrator.run(ctx)
        except QuotaDeferred:
            self.store.finish_run(run_id, "failed", "quota_deferred", models_answered=json.dumps(ctx.models_answered))
            trace.step("service", "run_ended", {"status": "failed", "reason": "quota_deferred"},
                       log={"status": "failed", "reason": "quota_deferred"})
            raise
        except Exception as e:  # the run's owner closes it: an unexpected error becomes internal_error
            exc_type = error_type(e)
            outcome = Outcome("failed", "internal_error")
        shown = outcome.shown or FIXED.get(outcome.status, outcome.reply)
        if outcome.status != "failed":
            self._append(cid, "assistant", shown, run_id)
        self.store.finish_run(run_id, outcome.status, outcome.reason, models_answered=json.dumps(ctx.models_answered),
                              approval_id=outcome.approval_id)
        trace.step("service", "run_ended", {"status": outcome.status, "reason": outcome.reason,
                                            "approval_id": outcome.approval_id, "error_type": exc_type},
                   log={"status": outcome.status, "reason": outcome.reason, "approval_id": outcome.approval_id,
                        "error_type": exc_type})
        return {"conversation_id": cid, "run_id": run_id, "status": outcome.status, "reason": outcome.reason,
                "reply": shown if outcome.status != "failed" else None, "approval_id": outcome.approval_id,
                "approval_status": outcome.approval_status, "route": outcome.route}

    # background work -------------------------------------------------------------------------------
    def submit_batch(self, tickets, submit_key):
        ids, created = [], []
        for i, t in enumerate(tickets):
            job_id, new = self.jobs.submit("batch_ticket", {"customer": t["customer"], "question": t["question"]},
                                           f"{submit_key}:{i}")
            ids.append(job_id)
            created.append(new)
        return ids, not any(created)

    def approval(self, approval_id):
        row = self.store.db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return dict(row) if row else None

    def decide(self, reviewer, approval_id, decision, fingerprint):
        a = self.approval(approval_id)
        if a is None:
            raise NotFound("approval_not_found")
        if a["status"] != "pending":
            raise Conflict("already_decided")
        if fingerprint != a["fingerprint"]:
            raise Conflict("fingerprint_mismatch")  # the reviewer must have seen this exact action
        if decision == "reject":
            self.store.db.execute("UPDATE approvals SET status = 'rejected', decided_by = ?, decided_at = ? WHERE id = ?",
                                  (reviewer, self.env.clock.now(), approval_id))
            return {"approval_id": approval_id, "status": "rejected"}
        job_id, _ = self.jobs.submit("execute_refund", {"approval_id": approval_id}, f"refund:{approval_id}")
        self.store.db.execute("UPDATE approvals SET status = 'approved', decided_by = ?, decided_at = ?, job_id = ? WHERE id = ?",
                              (reviewer, self.env.clock.now(), job_id, approval_id))
        return {"approval_id": approval_id, "status": "approved", "job_id": job_id}

    # finishing a refund, and the dead letter: one transaction in app.db (PROTOCOL-ADDENDUM.md) ------------
    def finish_refund(self, job, worker, result):
        """Mark the job succeeded and the approval executed in one transaction, or neither."""
        try:
            with self.jobs.transaction() as db:
                self.jobs.complete(job["id"], worker, result)
                crash_point("worker.finish.after_job_update")  # inside the transaction: both roll back
                db.execute("UPDATE approvals SET status = 'executed', result = ? WHERE id = ?",
                           (json.dumps(result, sort_keys=True), job["payload"]["approval_id"]))
        except LeaseLost:
            self.jobs._event(job["id"], "refused_lease_lost", worker=worker)
            raise

    def _on_dead_letter(self, db, job, error_code):
        """Called by jobs.py inside the transaction that dead-letters the job, with that transaction's
        connection. Must not begin, commit or roll back."""
        if job["kind"] == "execute_refund":
            db.execute("UPDATE approvals SET status = 'execution_failed', result = ? WHERE id = ?",
                       (json.dumps({"error": error_code}), job["payload"]["approval_id"]))

    def set_approval_status(self, approval_id, status, result=None):
        self.store.db.execute("UPDATE approvals SET status = ?, result = ? WHERE id = ?",
                              (status, json.dumps(result, sort_keys=True) if result else None, approval_id))
