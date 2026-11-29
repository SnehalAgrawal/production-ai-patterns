"""Stage 11: a regulated customer. Stage 10, with an append-only audit record per decision (audit.py), a decision
endpoint that answers from that record alone, and erasure of a user's stored content that leaves the record intact.
Approvals that wait for days would get a durable workflow engine (ADR-0011-A1): accepted, not built here.

From stage 10: a model deprecation. Stage 9, with releases: a manifest pins every prompt version and model snapshot
(plus the tool schemas, the code, each tenant's index and the evaluation set); the release id goes on every record;
a candidate is evaluated per tenant, serves a share of new conversations, and is promoted; any earlier release can be
activated again by reference, after a preflight that refuses a retired model.

From stage 9: a second customer company. Stage 8, with the tenant taken from identity and carried everywhere: every
store query, retrieval (an index per tenant), tools (each tenant's billing), approvals, jobs, the ledger, metrics and
the release gate (evaluation sliced by tenant). Operators and reviewers see only their own tenant. Per-tenant knobs
live in tenants.json.

From stage 8: a bulk import. Stage 7, with a background path: POST /admin/imports returns 202 with a job id at once;
the articles are queued as messages, and a worker (started by start()) tags and indexes them in the gateway's bulk
lane. GET /admin/imports/{id} shows the job's progress and dead letters.

From stage 7: an outage at the provider. Stage 6, with retries only in `llm.chat()`, a circuit breaker, and degraded
modes. A degraded reply is marked as such and lists the help-center sections it found.

The recovery wave (PROTOCOL-ADDENDUM-2.md): when the provider comes back, the edge admits chat turns to the model at a
ramp, and pauses them all while the provider's rate-limit window is used up; a turn not admitted gets the degraded
reply without a model call. Every degraded reply says when to try again (`retry_after_s`), with jitter from a
generator seeded with the instance's name.

From stage 6: a cost spike. Stage 5, with every model call attributed and priced, a budget per run, and a costs report.

Every call, from chat, the release gate or an import, goes through `llm.chat()` with its tags and lands in the
ledger. GET /admin/costs groups the ledger by feature and prompt version, and gives a cost per successful task. The
title call for new conversations is gone: the report showed it cost money and nothing read its output.

From stage 5:
Chat passes its 10-second deadline to orchestration, which gives every call what is left of it; a request that runs
out of time gets 504. The pieces of a streamed reply the customer has already seen are returned with their times.

From stage 4:
The duplicate-charge workflow now ends with a pending approval, not an action. A reviewer sees the evidence and the
exact action, and approves it by its SHA-256. The approval is saved as approved before billing is called, and the
refund carries the key `refund:<approval id>`, which billing enforces. If billing's answer is lost, the approval is
marked unknown, and a resume repeats the same refund with the same key: billing replays the first result. Nothing
here asks the model again.
"""

import json
import random
from pathlib import Path

import llm
import metrics
import releases
from audit import AuditLog
from edge import Edge
from evals import Evaluator
from jobs import Queue
from orchestration import DeadlineExceeded, Orchestrator
from records import Trace
from retrieval import Retrieval
from store import Store
from tools import RefundRejected, RefundUnknown, Tools, execute_refund
from worker import Worker

HERE = Path(__file__).resolve().parent
def eval_user(tenant):
    return {"user": "evaluation", "customer": None, "role": "operator", "tenant": tenant}
FIXED_ERROR = "The assistant is unavailable right now. Please try again later or contact support through live chat."


def respond(status, body):
    return {"status": status, "body": body}


class NullTrace:
    """Evaluation runs record nothing in the production traces."""

    def span(self, *args, **kwargs):
        return self

    def end_span(self, **kwargs):
        pass

    def set(self, **kwargs):
        pass

    def used(self, prompt, model):
        pass

    def add_tokens(self, tokens_in, tokens_out):
        pass


class System:
    def __init__(self, world, workdir, instance="a"):
        self.world = world
        self.workdir = Path(workdir)
        self.instance = instance
        self.settings = json.loads((HERE / "settings.json").read_text())
        self.prompts = json.loads((HERE / "prompts.json").read_text())
        self.store = Store(world, self.workdir / "app.db", self.settings)
        self.edge = Edge(world, self.store, self.settings, instance)
        self.jitter = random.Random(f"jitter:{instance}")
        self.tenants = {k: v for k, v in json.loads((HERE / "tenants.json").read_text()).items() if k != "_note"}
        self.retrieval = Retrieval(world, self.settings, self.tenants)
        self.retrieval.build_if_needed()
        self.tools = Tools(world, self.settings)
        self.audit = AuditLog(self.store)
        self.orchestrator = Orchestrator(self)
        self.evaluator = Evaluator(self.evaluate_answer)
        self.queue = Queue(self.store, self.settings)
        if self.store.flag("active_release") is None:
            first = self.build_manifest(self.settings["prompts_active"], self.settings["models"])
            self.store.set_flag("active_release", self.store.create_release({"first": True}, "deploy", first, "active"))

    def build_manifest(self, prompts, models):
        return releases.build(prompts, models, {t: self.retrieval.version(t) for t in self.tenants},
                              self.evaluator.set_sha)

    def release_ref(self, release_id):
        return {"id": release_id, "manifest": self.store.release(release_id)["manifest"]}

    def active_release(self):
        return self.release_ref(self.store.flag("active_release"))

    def serving_release(self, conversation):
        """The release for a conversation: the one it started on while that is still active or in canary; a new
        conversation joins the canary at its share; everything else follows the active release."""
        active, canary = self.store.flag("active_release"), self.store.flag("canary_release")
        current = conversation.get("release_id")
        if current not in (active, canary) or current is None:
            share = self.settings["canary_share_pct"]
            current = canary if canary and current is None and releases.in_canary(conversation["id"], share) else active
            self.store.set_conversation_release(conversation["id"], current)
        return self.release_ref(current)

    def start(self):
        Worker(self, f"worker-{self.instance}").start()

    def active(self, prompt):
        return self.active_release()["manifest"]["prompts"][prompt]

    # -- routing -----------------------------------------------------------------------------------------------------
    def handle(self, request):
        started = self.world.rt.now()
        request_id = self.store.next_id("req")
        user = self.edge.authenticate(request.get("token"))
        if user is None:
            response = respond(401, {"error": "unauthenticated"})
        elif not self.edge.authorize(user, request["method"], request["path"]):
            response = respond(403, {"error": "forbidden"})
        else:
            response = self.route(request, user, request_id)
        self.edge.record(request_id, request, user, response, started)
        return response

    def route(self, request, user, request_id):
        method, path, body = request["method"], request["path"].split("?", 1)[0], request.get("body") or {}
        if (method, path) == ("POST", "/chat"):
            return self.chat(body, user, request_id)
        if method == "GET" and path.startswith("/admin/requests/"):
            trace = self.store.trace(path.rsplit("/", 1)[1], user["tenant"])
            return respond(200, trace) if trace else respond(404, {"error": "not_found"})
        if (method, path) == ("POST", "/admin/kill-switch"):
            self.store.set_flag("kill_switch", "on" if body.get("on") else "off")
            return respond(200, {"kill_switch": self.store.flag("kill_switch")})
        if method == "GET" and path.startswith("/admin/decisions/"):
            return self.decision(path.rsplit("/", 1)[1], user["tenant"])
        if (method, path) == ("GET", "/admin/audit/verify"):
            return respond(200, self.audit.verify())
        if (method, path) == ("POST", "/admin/erasure"):
            if not body.get("user"):
                return respond(400, {"error": "no_user"})
            return respond(200, self.store.erase_user_content(user["tenant"], body["user"]))
        if (method, path) == ("GET", "/admin/costs"):
            return respond(200, self.store.costs(user["tenant"]))
        if (method, path) == ("GET", "/admin/metrics"):
            return respond(200, metrics.compute(self.store, user["tenant"]))
        if (method, path) == ("GET", "/approvals"):
            status = request["path"].split("status=", 1)[1] if "status=" in request["path"] else "pending"
            rows = self.store.approvals(status, user["tenant"])
            return respond(200, {"approvals": [{k: r[k] for k in ("id", "charge_id", "amount_cents", "status",
                                                                  "created_at")} for r in rows]})
        if method == "GET" and path.startswith("/approvals/"):
            approval = self.store.approval(path.split("/")[2], user["tenant"])
            if approval is None:
                return respond(404, {"error": "not_found"})
            return respond(200, {k: approval[k] for k in ("id", "status", "action", "action_sha256", "evidence",
                                                          "result")})
        if method == "POST" and path.startswith("/approvals/") and path.endswith("/resume"):
            return self.resume(path.split("/")[2], user)
        if method == "POST" and path.startswith("/approvals/"):
            return self.decide(path.split("/")[2], body, user)
        if (method, path) == ("POST", "/admin/releases"):
            return self.release(body, user)
        if method == "POST" and path.startswith("/admin/releases/") and path.endswith("/promote"):
            return self.promote(path.split("/")[3])
        if method == "POST" and path.startswith("/admin/releases/") and path.endswith("/activate"):
            return self.activate(path.split("/")[3])
        if method == "GET" and path.startswith("/admin/releases/"):
            release = self.store.release(path.rsplit("/", 1)[1])
            return respond(200, release) if release else respond(404, {"error": "not_found"})
        if (method, path) == ("POST", "/admin/imports"):
            articles = list(body.get("articles") or [])
            if not articles:
                return respond(400, {"error": "no_articles"})
            job_id = self.queue.submit(user["tenant"], "import", articles, user["user"])
            return respond(202, {"job_id": job_id, "articles": len(articles)})
        if method == "GET" and path.startswith("/admin/imports/"):
            job = self.queue.job(path.rsplit("/", 1)[1], user["tenant"])
            return respond(200, job) if job else respond(404, {"error": "not_found"})
        return respond(404, {"error": "not_found"})

    # -- chat ----------------------------------------------------------------------------------------------------------
    def chat(self, body, user, request_id):
        trace = Trace(self.store, request_id, user).span("edge")
        refused = self.edge.admit_chat(user, body)
        if refused is not None:
            trace.finish("fallback" if refused["body"].get("fallback") else "refused")
            return refused
        message = body["message"]
        trace.question(message)
        conversation_id = body.get("conversation_id")
        if conversation_id:
            if self.store.conversation(conversation_id, user["tenant"], user["customer"]) is None:
                trace.finish("refused")
                return respond(404, {"error": "conversation_not_found"})
        else:
            conversation_id = self.store.create_conversation(user["tenant"], user["customer"], user["user"])
        release = self.serving_release(self.store.conversation(conversation_id, user["tenant"], user["customer"]))
        history = self.store.history(conversation_id, self.settings["history_messages"])
        trace.set(conversation_id=conversation_id, release_id=release["id"])
        shown = []
        try:
            if self.edge.admit_model(user):
                reply, outcome, citations = self.orchestrator.run(message, history, release, user, trace,
                                                                  deadline_s=self.settings["chat_deadline_s"],
                                                                  shown=shown, request_id=request_id)
            else:
                reply, outcome, citations = self.orchestrator.without_model(message, user, trace,
                                                                            self.settings["chat_deadline_s"])
        except llm.LLMError as error:
            trace.end_span(error=error.code)
            trace.finish("error")
            return respond(503, {"error": "model_unavailable", "reply": FIXED_ERROR, "request_id": request_id})
        except DeadlineExceeded:
            trace.finish("deadline_exceeded")
            return respond(504, {"error": "deadline_exceeded", "reply": FIXED_ERROR, "request_id": request_id})
        # store and log
        trace.span("store")
        question_ref, reply_ref = self.store.add_turns(conversation_id, [("user", message), ("assistant", reply)])
        trace.set(question_ref=question_ref, reply_ref=reply_ref)
        trace.finish(outcome)
        response = respond(200, {"reply": reply, "citations": citations, "conversation_id": conversation_id,
                                 "request_id": request_id, "outcome": outcome, "release_id": release["id"]})
        if outcome == "degraded":
            response["body"].update(degraded=True, sections=citations, citations=[],
                                    retry_after_s=self.edge.retry_after(self.jitter, user))
        response["chunks"] = [[round(t, 3), text] for t, text in shown]
        return response

    def evaluate_answer(self, message, release, tenant):
        try:
            reply, outcome, _ = self.orchestrator.run(message, [], release, eval_user(tenant), NullTrace(), feature="evaluation",
                                         workload="bulk")
        except llm.LLMError:
            return None
        # A reply the model didn't write (an error, a degraded or held reply) says nothing about the candidate.
        return reply if outcome in ("answered", "declined") else None

    # -- approvals -------------------------------------------------------------------------------------------------------
    def decide(self, approval_id, body, user):
        approval = self.store.approval(approval_id, user["tenant"])
        if approval is None:
            return respond(404, {"error": "not_found"})
        decision = body.get("decision")
        if decision not in ("approve", "reject"):
            return respond(400, {"error": "invalid_decision"})
        if body.get("action_sha256") != approval["action_sha256"]:
            return respond(409, {"error": "action_changed"})
        status = "approved" if decision == "approve" else "rejected"
        # The decision is saved before anything acts on it.
        if not self.store.set_approval(approval_id, ("pending",), status=status, decided_at=self.store.now(),
                                       decided_by=user["user"]):
            return respond(409, {"error": "already_decided",
                                 "state": self.store.approval(approval_id, user["tenant"])["status"]})
        self.audit.append(user["tenant"], approval_id, "decision",
                          {"approver": user["user"], "decision": status, "action_sha256": body["action_sha256"]})
        if status == "rejected":
            return respond(200, {"state": "rejected"})
        return self.execute(approval_id, user["tenant"])

    def resume(self, approval_id, user):
        approval = self.store.approval(approval_id, user["tenant"])
        if approval is None:
            return respond(404, {"error": "not_found"})
        if approval["status"] not in ("approved", "unknown"):
            return respond(409, {"error": "nothing_to_resume", "state": approval["status"]})
        return self.execute(approval_id, user["tenant"])

    def execute(self, approval_id, tenant):
        """Carry out a recorded decision. A retry repeats it with the same key; it never asks the model again."""
        approval = self.store.approval(approval_id, tenant)
        action = approval["action"]
        try:
            result = execute_refund(self.world, tenant, action["charge_id"], action["amount_cents"],
                                    key=f"refund:{approval_id}",
                                    timeout=self.settings["refund_timeout_s"])
        except RefundUnknown:
            self.store.set_approval(approval_id, ("approved", "unknown"), status="unknown")
            self.audit.append(tenant, approval_id, "outcome", {"state": "unknown"})
            return respond(202, {"state": "unknown", "detail": "billing's answer was lost; resume to find out"})
        except RefundRejected as error:
            self.store.set_approval(approval_id, ("approved", "unknown"), status="failed", result={"error": str(error)})
            self.audit.append(tenant, approval_id, "outcome", {"state": "failed", "error": str(error)})
            return respond(200, {"state": "failed", "error": str(error)})
        self.store.set_approval(approval_id, ("approved", "unknown"), status="executed", result=result)
        self.audit.append(tenant, approval_id, "outcome", {"state": "executed", "refund_id": result["refund_id"],
                                                           "replayed": result["replayed"]})
        return respond(200, {"state": "executed", "result": result})

    def decision(self, decision_id, tenant):
        """Reconstruct a decision from its audit entries: nothing is re-run and no model is asked. The only other read
        is whether the customer's question text is still retained."""
        record = self.audit.decision(decision_id, tenant)
        if record is None:
            return respond(404, {"error": "not_found"})
        request = self.store.trace(record["asked"].get("request_id") or "", tenant)
        ref = request.get("question_ref") if request else None
        record["asked"]["question_text_retained"] = bool(ref and self.store.content(ref))
        return respond(200, record)

    # -- admin -----------------------------------------------------------------------------------------------------------
    def release(self, body, user):
        """A change to the active manifest: {"prompt", "version"}, or {"prompts": {...}, "models": {...}}. The gate runs
        in the background (stage 8) and per tenant (stage 9); a candidate that passes goes to canary, not to everyone."""
        prompts = dict(body.get("prompts") or {})
        if body.get("prompt"):
            prompts[body["prompt"]] = body.get("version")
        models = dict(body.get("models") or {})
        if not prompts and not models:
            return respond(400, {"error": "empty_release"})
        if any(f"{role}/{v}" not in self.prompts for role, v in prompts.items()):
            return respond(400, {"error": "unknown_prompt_version"})
        if any(m not in self.settings["known_models"] for m in models.values()):
            return respond(400, {"error": "unknown_model"})
        if any(not llm.priced(m) for m in models.values()):
            return respond(400, {"error": "unpriced_model"})
        current = self.active_release()
        candidate = self.build_manifest(dict(current["manifest"]["prompts"], **prompts),
                                        dict(current["manifest"]["models"], **models))
        release_id = self.store.create_release({"prompts": prompts, "models": models}, user["user"], candidate)
        self.world.rt.spawn(self.run_gate, release_id, current, name=f"gate {release_id}")
        return respond(202, {"release_id": release_id, "state": "evaluating"})

    def run_gate(self, release_id, current):
        gate = self.evaluator.gate(current, self.release_ref(release_id))
        if gate["regressions"] or gate["not_evaluated"]:
            gate["error"] = "evaluation_regression" if gate["regressions"] else "evaluation_incomplete"
            self.store.finish_release(release_id, "refused", gate)
            return
        self.store.finish_release(release_id, "canary", gate)
        self.store.set_flag("canary_release", release_id)

    def promote(self, release_id):
        record = self.store.release(release_id)
        if record is None or record["state"] != "canary":
            return respond(409, {"error": "not_in_canary"})
        return self.activate(release_id)

    def activate(self, release_id):
        """Make a release active: a promotion, a rollback or a roll-forward is the same change of reference."""
        record = self.store.release(release_id)
        if record is None or record["state"] in ("evaluating", "refused"):
            return respond(409, {"error": "not_activatable"})
        problems = releases.preflight(record["manifest"], self.settings["model_retirements"], self.world.rt.now(),
                                      self.retrieval.index_exists)
        if problems:
            return respond(409, {"error": "preflight_failed", "problems": problems})
        previous = self.store.flag("active_release")
        if previous != release_id:
            self.store.set_release_state(previous, "superseded")
        self.store.set_release_state(release_id, "active")
        self.store.set_flag("active_release", release_id)
        if self.store.flag("canary_release") == release_id:
            self.store.set_flag("canary_release", "")
        return respond(200, {"active": release_id, "previous": previous})
