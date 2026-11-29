"""Stage 0: the prototype. One process, one handler.

POST /chat runs six plain steps: validate, retrieve, call, check, decide, log. Conversations live in this process's
memory. Two admin endpoints exist because the team needed them: one switches the active prompt version, and one runs
the index-build script for uploaded articles (a tagger call per article, 8 at a time, inside the request).
"""

import json
from pathlib import Path

import llm
from checks import check_answer, parse_answer
from records import Records
from retrieval import Retrieval

HERE = Path(__file__).resolve().parent
FIXED_DECLINE = "I couldn't find a reliable answer to that in the help center. Please contact support through live chat."
FIXED_ERROR = "The assistant is unavailable right now. Please try again later or contact support through live chat."


def respond(status, body):
    return {"status": status, "body": body}


class System:
    def __init__(self, world, workdir, instance="a"):
        self.world = world
        self.workdir = Path(workdir)
        self.instance = instance
        self.settings = json.loads((HERE / "settings.json").read_text())
        self.prompts = json.loads((HERE / "prompts.json").read_text())
        self.active = dict(self.settings["prompts_active"])
        self.conversations = {}
        self.records = Records(self.workdir / f"records-{instance}.jsonl")
        self.retrieval = Retrieval(world, self.settings)
        self.retrieval.build_if_needed()
        self._ids = 0

    def start(self):
        pass

    def _next_id(self, kind):
        self._ids += 1
        return f"{kind}-{self.instance}-{self._ids:04d}"

    # -- routing -----------------------------------------------------------------------------------------------------
    def handle(self, request):
        method, path, body = request["method"], request["path"], request.get("body") or {}
        if (method, path) == ("POST", "/chat"):
            return self.chat(body)
        if method == "GET" and path.startswith("/admin/requests/"):
            record = self.records.get(path.rsplit("/", 1)[1])
            return respond(200, record) if record else respond(404, {"error": "not_found"})
        if (method, path) == ("POST", "/admin/releases"):
            return self.release(body)
        if (method, path) == ("POST", "/admin/imports"):
            return self.import_articles(body)
        return respond(404, {"error": "not_found"})

    # -- chat ----------------------------------------------------------------------------------------------------------
    def chat(self, body):
        request_id = self._next_id("req")
        started = self.world.rt.now()
        message = body.get("message")
        # 1 validate
        if not isinstance(message, str) or not message.strip():
            return respond(400, {"error": "empty_message"})
        if len(message) > self.settings["max_message_chars"]:
            return respond(400, {"error": "message_too_long"})
        conversation_id = body.get("conversation_id") or self._next_id("conv")
        history = self.conversations.setdefault(conversation_id, [])
        # 2 retrieve
        sections = self.retrieval.query(message)
        # 3 call
        version = self.active["drafter"]
        model = self.settings["models"]["drafter"]
        context = "\n\n".join(f"[{s['id']}]\n{s['text']}" for s in sections) or "(no sections found)"
        messages = [{"role": "system", "content": self.prompts[f"drafter/{version}"]},
                    *history[-self.settings["history_messages"]:],
                    {"role": "user", "content": f"Question: {message}\n\nHelp-center sections:\n{context}"}]
        record = {"request_id": request_id, "at": started, "prompt_version": f"drafter/{version}", "model": model}
        try:
            result = llm.chat(self.world, self.settings, model=model, messages=messages,
                              timeout=self.settings["call_timeout_s"])
        except llm.LLMError as error:
            self.records.write(dict(record, tokens_in=0, tokens_out=0, outcome="error", error=error.code))
            return respond(503, {"error": "model_unavailable", "reply": FIXED_ERROR, "request_id": request_id})
        # 4 check
        parsed, problem = parse_answer(result["content"])
        problems = [problem] if problem else check_answer(parsed, sections)
        # 5 decide
        if problems:
            reply, outcome, citations = FIXED_DECLINE, "declined", []
        else:
            reply, outcome, citations = parsed["answer"], "answered", parsed["citations"]
        history.extend([{"role": "user", "content": message}, {"role": "assistant", "content": reply}])
        # 6 log
        self.records.write(dict(record, tokens_in=result["tokens_in"], tokens_out=result["tokens_out"],
                                outcome=outcome, problems=problems))
        return respond(200, {"reply": reply, "citations": citations, "conversation_id": conversation_id,
                             "request_id": request_id, "outcome": outcome})

    # -- admin -----------------------------------------------------------------------------------------------------------
    def release(self, body):
        prompt, version = body.get("prompt"), body.get("version")
        if f"{prompt}/{version}" not in self.prompts:
            return respond(400, {"error": "unknown_prompt_version"})
        self.active[prompt] = version
        return respond(200, {"active": dict(self.active)})

    def import_articles(self, body):
        articles = list(body.get("articles") or [])
        results = {"imported": 0, "failed": 0}

        def work():
            while articles:
                article = articles.pop(0)
                messages = [{"role": "system", "content": self.prompts[f"tagger/{self.active['tagger']}"]},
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
