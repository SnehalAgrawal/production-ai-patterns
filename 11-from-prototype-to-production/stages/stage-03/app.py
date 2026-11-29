"""Stage 3: questions only the records can answer. Stage 2, with orchestration and read-only tools.

POST /chat: the edge, then orchestration decides the path (help center, a fixed workflow for duplicate charges, an
agent loop for other billing questions, or a person), then the reply is stored. The release gate runs the
evaluation set through the same orchestration.
"""

import json
from pathlib import Path

import llm
import metrics
from edge import Edge
from evals import Evaluator
from orchestration import Orchestrator
from records import Trace
from retrieval import Retrieval
from store import Store
from tools import Tools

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
        if (method, path) == ("GET", "/admin/metrics"):
            return respond(200, metrics.compute(self.store))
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
            new = False
        else:
            conversation_id, new = self.store.create_conversation(user["customer"], user["user"]), True
        history = self.store.history(conversation_id, self.settings["history_messages"])
        trace.set(conversation_id=conversation_id)
        try:
            reply, outcome, citations = self.orchestrator.run(message, history, self.versions(), user, trace)
        except llm.LLMError as error:
            trace.end_span(error=error.code)
            trace.finish("error")
            return respond(503, {"error": "model_unavailable", "reply": FIXED_ERROR, "request_id": request_id})
        # store and log
        trace.span("store")
        question_ref, reply_ref = self.store.add_turns(conversation_id, [("user", message), ("assistant", reply)])
        trace.set(question_ref=question_ref, reply_ref=reply_ref)
        trace.finish(outcome)
        if new:
            self.title(conversation_id, message)
        return respond(200, {"reply": reply, "citations": citations, "conversation_id": conversation_id,
                             "request_id": request_id, "outcome": outcome})

    def versions(self):
        return {p: self.active(p) for p in self.settings["prompts_active"]}

    def evaluate_answer(self, message, versions):
        try:
            reply, outcome, _ = self.orchestrator.run(message, [], versions, EVAL_USER, NullTrace())
        except llm.LLMError:
            return None
        # A reply the model didn't write (an error, a degraded or held reply) says nothing about the candidate.
        return reply if outcome in ("answered", "declined") else None

    def title(self, conversation_id, message):
        messages = [{"role": "system", "content": self.prompts[f"title/{self.active('title')}"]},
                    {"role": "user", "content": message}]
        try:
            result = llm.chat(self.world, self.settings, model=self.settings["models"]["title"], messages=messages,
                              timeout=self.settings["call_timeout_s"])
            self.store.set_title(conversation_id, json.loads(result["content"]).get("title"))
        except (llm.LLMError, ValueError):
            pass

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
                                      messages=messages, timeout=self.settings["call_timeout_s"])
                    tags = json.loads(result["content"]).get("tags", [])
                except (llm.LLMError, ValueError):
                    results["failed"] += 1
                    continue
                self.retrieval.add_article(article, tags)
                results["imported"] += 1

        self.world.rt.gather([work] * self.settings["import_parallel"], name="import")
        return respond(200, results)
