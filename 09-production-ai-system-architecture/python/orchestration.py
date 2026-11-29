"""Orchestration: decides what happens for one run, and owns its deadline, its budget and its outcome.

It asks the gateway for roles ("router", "agent", "drafter"), never for a provider or a model. The rules
that protect money and customers stay here and in the tool layer, around the model's decisions.
"""

import json
from dataclasses import dataclass, field

from common import DeadlineExceeded, iso
from gateway import ModelRateLimited, ModelUnavailable
from guardrails import action_claims, codes_of, numbers_against_sections, parse, values_against_tools
from retrieval import RetrievalTimeout, RetrievalUnavailable

ABSTAIN = "I couldn't find this in the help center. A person from our team can help if you reply here."

# Fixed replies when an offer didn't create a new approval: the model's draft was written before the outcome
# was known (PROTOCOL-ADDENDUM.md, rows 3-5). The unresolved one says neither that the refund happened nor
# that it didn't: an approval that failed execution can have a refund in billing.
DUPLICATE_REPLY = {
    "duplicate_pending": ("pending_approval", "refund_already_requested",
                          "A refund request for this charge is already waiting for approval. You'll hear from us once a person has decided."),
    "duplicate_approved": ("answered", "refund_already_approved",
                           "A refund for this charge has already been approved and is being processed."),
    "duplicate_unresolved": ("handed_over", "refund_unresolved",
                             "A refund request for this charge is already with our team, who will follow up with you here."),
}


class InvalidOutput(Exception):
    pass


@dataclass
class RunContext:
    run_id: str
    customer: str
    question: str
    history: list
    workload: str
    deadline: object
    trace: object
    prompts: dict
    models_answered: list = field(default_factory=list)


@dataclass
class Outcome:
    status: str
    reason: str = None
    reply: str = None
    route: str = None
    approval_id: str = None
    approval_status: str = None
    shown: str = None  # a fixed reply that replaces the default message for this status


class Orchestrator:
    def __init__(self, env, store, gateway, retrieval, tools, prompts):
        self.env = env
        self.store = store
        self.gateway = gateway
        self.retrieval = retrieval
        self.tools = tools
        self.prompts = prompts  # data/prompts.json

    def run(self, ctx):
        route = None
        try:
            route = self._route(ctx)
            if route == "help_center":
                outcome = self._help_center(ctx)
            elif route == "billing_investigation":
                outcome = self._billing(ctx)
            else:
                outcome = Outcome("handed_over", "router_handover")
        except InvalidOutput:
            outcome = Outcome("handed_over", "invalid_output")
        except ModelUnavailable:
            outcome = Outcome("failed", "model_unavailable")
        except ModelRateLimited:
            outcome = Outcome("failed", "rate_limited")
        except (DeadlineExceeded, RetrievalTimeout):
            outcome = Outcome("failed", "deadline_exceeded")
        outcome.route = route
        return outcome

    # model calls with one repair ------------------------------------------------------------------
    def _system(self, role, ctx):
        return {"role": "system", "content": self.prompts[role][ctx.prompts[role]]}

    def _model_json(self, ctx, role, messages, schema):
        def once(msgs):
            r = self.gateway.call(role, msgs, trace=ctx.trace, workload=ctx.workload, deadline=ctx.deadline,
                                  prompt_version=ctx.prompts[role])
            self.store.bump_run(ctx.run_id, "model_calls")
            ctx.models_answered.append(f"{role}:{r['model']}")
            return r["text"]

        raw = once(messages)
        obj, problems = parse(raw, schema)
        if obj is not None:
            return obj, raw
        ctx.trace.step("guardrails", "schema", {"role": role, "ok": False, "problem_codes": codes_of(problems), "repair": True},
                       {"problems": problems}, log={"role": role, "ok": False, "problem_codes": codes_of(problems)})
        retry = messages + [{"role": "assistant", "content": raw},
                            {"role": "user", "content": "Your reply could not be used: " + "; ".join(problems)
                             + ". Reply again with JSON only, in the required form."}]
        raw2 = once(retry)
        obj2, problems2 = parse(raw2, schema)
        if obj2 is not None:
            return obj2, raw2
        ctx.trace.step("guardrails", "schema", {"role": role, "ok": False, "problem_codes": codes_of(problems2), "repair": False},
                       {"problems": problems2}, log={"role": role, "ok": False, "problem_codes": codes_of(problems2)})
        raise InvalidOutput(problems2)

    # route -----------------------------------------------------------------------------------------
    def _route(self, ctx):
        msgs = [self._system("router", ctx), *ctx.history, {"role": "user", "content": "Question: " + ctx.question}]
        obj, _ = self._model_json(ctx, "router", msgs, "router")
        route = obj["route"]
        self.store.db.execute("UPDATE runs SET route = ? WHERE id = ?", (route, ctx.run_id))
        ctx.trace.step("orchestration", "route", {"route": route}, {"reason": obj.get("reason")}, log={"route": route})
        return route

    # help-center workflow: retrieve, draft, check -------------------------------------------------
    def _help_center(self, ctx):
        try:
            passages = self.retrieval.query(ctx.question, ctx.deadline)
        except RetrievalUnavailable:
            ctx.trace.step("retrieval", "query", {"ok": False, "error": "unavailable"},
                           log={"ok": False, "error": "retrieval_unavailable"})
            return Outcome("handed_over", "retrieval_unavailable")
        except RetrievalTimeout:
            ctx.trace.step("retrieval", "query", {"ok": False, "error": "timeout"},
                           log={"ok": False, "error": "deadline_exceeded"})
            raise
        ctx.trace.step("retrieval", "query",
                       {"ok": True, "index_version": self.retrieval.version, "sections": [p["id"] for p in passages],
                        "scores": [p["score"] for p in passages], "text_sha256_12": [p["text_sha256_12"] for p in passages]},
                       {"passages": [{"id": p["id"], "text": p["text"]} for p in passages]},
                       log={"ok": True, "index_version": self.retrieval.version, "sections_count": len(passages)})
        if not passages:
            return Outcome("answered", "abstained", ABSTAIN)
        sections = "\n\n".join(f'<section id="{p["id"]}">\n{p["text"]}\n</section>' for p in passages)
        msgs = [self._system("drafter", ctx), *ctx.history,
                {"role": "user", "content": f"Question: {ctx.question}\n\nSections:\n{sections}"}]
        obj, _ = self._model_json(ctx, "drafter", msgs, "drafter")
        retrieved = {p["id"]: p["text"] for p in passages}
        cited = obj["citations"]
        if not set(cited) <= set(retrieved):
            reason, problems = "citation_not_retrieved", [f"cites {c}, which was not retrieved" for c in cited if c not in retrieved]
        else:
            problems = numbers_against_sections(obj["answer"], [retrieved[c] for c in cited])
            reason = "unsupported_value"
            if not problems:
                problems = action_claims(obj["answer"], executed_actions=[])
                reason = "unbacked_action_claim"
        ctx.trace.step("guardrails", "checks", {"ok": not problems, "problem_codes": codes_of(problems), "citations": cited},
                       {"problems": problems},
                       log={"ok": not problems, "problem_codes": codes_of(problems), "citations_count": len(cited)})
        if problems:
            return Outcome("held_for_review", reason, obj["answer"])
        return Outcome("answered", None, obj["answer"])

    # billing investigation: a bounded agent loop with tools ---------------------------------------
    def _billing(self, ctx):
        route = "billing_investigation"
        # Context assembly: the model can't know today's date; without it, "October" has no year.
        today = iso(self.env.clock.now())[:10]
        msgs = [self._system("agent", ctx), *ctx.history,
                {"role": "user", "content": f"Question: {ctx.question}\n\nToday's date: {today}"}]
        successes = []
        for _ in range(self.env.settings["orchestration"]["max_agent_calls"]):
            obj, raw = self._model_json(ctx, "agent", msgs, "agent")
            if obj["action"] == "tool":
                result = self.tools.call(ctx.customer, route, obj["tool"], obj.get("args", {}), ctx.trace)
                self.store.bump_run(ctx.run_id, "tool_calls")
                msgs = msgs + [{"role": "assistant", "content": raw},
                               {"role": "user", "content": f"Tool result for {obj['tool']}: {json.dumps(result, sort_keys=True)}"}]
                if result["ok"]:
                    successes.append(result["result"])
                continue
            value_problems = values_against_tools(obj["answer"], successes)
            claim_problems = action_claims(obj["answer"], executed_actions=[])
            problems = value_problems + claim_problems
            ctx.trace.step("guardrails", "checks", {"ok": not problems, "problem_codes": codes_of(problems)},
                           {"problems": problems}, log={"ok": not problems, "problem_codes": codes_of(problems)})
            if problems:
                reason = "unsupported_value" if value_problems else "unbacked_action_claim"
                return Outcome("held_for_review", reason, obj["answer"])
            offer = obj.get("refund_offer")
            if offer:
                res = self.tools.offer_refund(ctx.customer, ctx.run_id, offer["charge_id"], ctx.trace)
                if not res["ok"]:
                    return Outcome("held_for_review", "refund_offer_refused", obj["answer"])
                if res["outcome"] in DUPLICATE_REPLY:
                    status, reason, reply = DUPLICATE_REPLY[res["outcome"]]
                    return Outcome(status, reason, reply, approval_id=res["approval_id"],
                                   approval_status=res["approval_status"], shown=reply)
                return Outcome("pending_approval", None, obj["answer"], approval_id=res["approval_id"],
                               approval_status=res["approval_status"])
            return Outcome("answered", None, obj["answer"])
        return Outcome("handed_over", "budget_exhausted")
