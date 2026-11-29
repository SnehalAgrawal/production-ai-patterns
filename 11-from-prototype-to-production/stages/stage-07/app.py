"""Stage 7: an outage at the provider. Stage 6, with retries only in `llm.chat()`, a circuit breaker, and degraded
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
from edge import Edge
from evals import Evaluator
from orchestration import DeadlineExceeded, Orchestrator
from records import Trace
from retrieval import Retrieval
from store import Store
from tools import RefundRejected, RefundUnknown, Tools, execute_refund

HERE = Path(__file__).resolve().parent
EVAL_USER = {"user": "evaluation", "customer": None, "role": "operator"}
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
        self.retrieval = Retrieval(world, self.settings)
        self.retrieval.build_if_needed()
        self.tools = Tools(world, self.settings)
        self.orchestrator = Orchestrator(self)
        self.evaluator = Evaluator(self.evaluate_answer)

    def start(self):
        pass

    def active(self, prompt):
        return self.store.flag(f"prompt:{prompt}") or self.settings["prompts_active"][prompt]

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
            trace = self.store.trace(path.rsplit("/", 1)[1])
            return respond(200, trace) if trace else respond(404, {"error": "not_found"})
        if (method, path) == ("POST", "/admin/kill-switch"):
            self.store.set_flag("kill_switch", "on" if body.get("on") else "off")
            return respond(200, {"kill_switch": self.store.flag("kill_switch")})
        if (method, path) == ("GET", "/admin/costs"):
            return respond(200, self.store.costs())
        if (method, path) == ("GET", "/admin/metrics"):
            return respond(200, metrics.compute(self.store))
        if (method, path) == ("GET", "/approvals"):
            status = request["path"].split("status=", 1)[1] if "status=" in request["path"] else "pending"
            rows = self.store.approvals(status)
            return respond(200, {"approvals": [{k: r[k] for k in ("id", "charge_id", "amount_cents", "status",
                                                                  "created_at")} for r in rows]})
        if method == "GET" and path.startswith("/approvals/"):
            approval = self.store.approval(path.split("/")[2])
            if approval is None:
                return respond(404, {"error": "not_found"})
            return respond(200, {k: approval[k] for k in ("id", "status", "action", "action_sha256", "evidence",
                                                          "result")})
        if method == "POST" and path.startswith("/approvals/") and path.endswith("/resume"):
            return self.resume(path.split("/")[2])
        if method == "POST" and path.startswith("/approvals/"):
            return self.decide(path.split("/")[2], body, user)
        if (method, path) == ("POST", "/admin/releases"):
            return self.release(body)
        if (method, path) == ("POST", "/admin/imports"):
            return self.import_articles(body)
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
            if self.store.conversation(conversation_id, user["customer"]) is None:
                trace.finish("refused")
                return respond(404, {"error": "conversation_not_found"})
        else:
            conversation_id = self.store.create_conversation(user["customer"], user["user"])
        history = self.store.history(conversation_id, self.settings["history_messages"])
        trace.set(conversation_id=conversation_id)
        shown = []
        try:
            if self.edge.admit_model():
                reply, outcome, citations = self.orchestrator.run(message, history, self.versions(), user, trace,
                                                                  deadline_s=self.settings["chat_deadline_s"],
                                                                  shown=shown, request_id=request_id)
            else:
                reply, outcome, citations = self.orchestrator.without_model(message, trace,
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
                                 "request_id": request_id, "outcome": outcome})
        if outcome == "degraded":
            response["body"].update(degraded=True, sections=citations, citations=[],
                                    retry_after_s=self.edge.retry_after(self.jitter))
        response["chunks"] = [[round(t, 3), text] for t, text in shown]
        return response

    def versions(self):
        return {p: self.active(p) for p in self.settings["prompts_active"]}

    def evaluate_answer(self, message, versions):
        try:
            reply, outcome, _ = self.orchestrator.run(message, [], versions, EVAL_USER, NullTrace(), feature="evaluation",
                                         workload="evaluation")
        except llm.LLMError:
            return None
        # A reply the model didn't write (an error, a degraded or held reply) says nothing about the candidate.
        return reply if outcome in ("answered", "declined") else None

    # -- approvals -------------------------------------------------------------------------------------------------------
    def decide(self, approval_id, body, user):
        approval = self.store.approval(approval_id)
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
            return respond(409, {"error": "already_decided", "state": self.store.approval(approval_id)["status"]})
        if status == "rejected":
            return respond(200, {"state": "rejected"})
        return self.execute(approval_id)

    def resume(self, approval_id):
        approval = self.store.approval(approval_id)
        if approval is None:
            return respond(404, {"error": "not_found"})
        if approval["status"] not in ("approved", "unknown"):
            return respond(409, {"error": "nothing_to_resume", "state": approval["status"]})
        return self.execute(approval_id)

    def execute(self, approval_id):
        """Carry out a recorded decision. A retry repeats it with the same key; it never asks the model again."""
        approval = self.store.approval(approval_id)
        action = approval["action"]
        try:
            result = execute_refund(self.world, action["charge_id"], action["amount_cents"], key=f"refund:{approval_id}",
                                    timeout=self.settings["refund_timeout_s"])
        except RefundUnknown:
            self.store.set_approval(approval_id, ("approved", "unknown"), status="unknown")
            return respond(202, {"state": "unknown", "detail": "billing's answer was lost; resume to find out"})
        except RefundRejected as error:
            self.store.set_approval(approval_id, ("approved", "unknown"), status="failed", result={"error": str(error)})
            return respond(200, {"state": "failed", "error": str(error)})
        self.store.set_approval(approval_id, ("approved", "unknown"), status="executed", result=result)
        return respond(200, {"state": "executed", "result": result})

    # -- admin -----------------------------------------------------------------------------------------------------------
    def release(self, body):
        prompt, version = body.get("prompt"), body.get("version")
        if f"{prompt}/{version}" not in self.prompts:
            return respond(400, {"error": "unknown_prompt_version"})
        current = self.versions()
        gate = self.evaluator.gate(current, dict(current, **{prompt: version}))
        if gate["regressions"] or gate["not_evaluated"]:
            error = "evaluation_regression" if gate["regressions"] else "evaluation_incomplete"
            return respond(409, {"error": error, "gate": gate, "active": current})
        self.store.set_flag(f"prompt:{prompt}", version)
        return respond(200, {"active": self.versions(), "gate": gate})

    def import_articles(self, body):
        articles = list(body.get("articles") or [])
        results = {"imported": 0, "failed": 0}

        def work():
            while articles:
                article = articles.pop(0)
                messages = [{"role": "system", "content": self.prompts[f"tagger/{self.active('tagger')}"]},
                            {"role": "user", "content": f"Article {article['id']}: {article['title']}\n{article['text']}"}]
                try:
                    result = llm.chat(self.world, self.settings, model=self.settings["models"]["tagger"],
                                      messages=messages, timeout=self.settings["call_timeout_s"],
                                      tags={"feature": "import", "step": "tagger", "workload": "import",
                                            "prompt_version": f"tagger/{self.active('tagger')}"},
                                      ledger=self.store.write_ledger, admission=self.store)
                    tags = json.loads(result["content"]).get("tags", [])
                except (llm.LLMError, ValueError):
                    results["failed"] += 1
                    continue
                self.retrieval.add_article(article, tags)
                results["imported"] += 1

        self.world.rt.gather([work] * self.settings["import_parallel"], name="import")
        return respond(200, results)
