"""Orchestration: which path a question takes, and the steps of each path.

- A router (one model call) picks the path: help center, duplicate charge, another billing question, or a person.
- **Help center**: retrieve, draft, check, decide (the pipeline of stages 0 to 2).
- **Duplicate charge**, a fixed workflow written as code: the customer's payments for the month, the refund status
  of each charge in a duplicated invoice, then one model call to explain them. Code finds the duplicate; the model
  only writes the explanation, which is checked against the records it was shown. Then code offers a refund of the
  later charge as a pending approval for a person, unless one is already open for that charge. The reply says what
  is true: a refund has been requested, not made.
- **Another billing question**, an agent loop: the model chooses tools until it answers, at most 5 model calls. Its
  answer is checked against every tool result of the run. A tool call that timed out is retried once.

Each model call goes through `llm.chat()`, wrapped in the handler's retry loop from stage 1.
"""

import hashlib
import json
from datetime import datetime, timezone

import llm
from checks import check_answer, check_values, parse_answer, parse_json
from tools import ToolTimeout, describe_charge, dollars

FIXED_DECLINE = "I couldn't find a reliable answer to that in the help center. Please contact support through live chat."
FIXED_HANDOVER = "I've passed your question to our support team, who will reply in this conversation."
FIXED_REQUESTED = ("I've asked our billing team to approve a refund of {amount} for {charge}. "
                   "You'll see the result here once a person has approved it.")
FIXED_ALREADY_REQUESTED = "A refund for {charge} is already waiting for a person's approval."
FIXED_NO_DUPLICATE = "I couldn't find a duplicate charge on your account for that month. Our support team can look further."


def action_sha(action):
    return hashlib.sha256(json.dumps(action, sort_keys=True).encode()).hexdigest()


class Orchestrator:
    def __init__(self, system):
        self.world = system.world
        self.settings = system.settings
        self.prompts = system.prompts
        self.retrieval = system.retrieval
        self.tools = system.tools
        self.store = system.store

    def today(self):
        return datetime.fromtimestamp(self.world.rt.now(), tz=timezone.utc).strftime("%Y-%m-%d")

    def call(self, role, versions, messages, trace):
        model = self.settings["models"][role]
        trace.span("model_call", role=role, prompt=f"{role}/{versions[role]}", model=model)
        trace.used(f"{role}/{versions[role]}", model)
        system = {"role": "system", "content": self.prompts[f"{role}/{versions[role]}"]}
        result = self.call_with_retry(model=model, messages=[system, *messages])
        trace.add_tokens(result["tokens_in"], result["tokens_out"])
        return result

    def call_with_retry(self, **kwargs):
        retry = self.settings["handler_retry"]
        for attempt in range(1, retry["attempts"] + 1):
            try:
                return llm.chat(self.world, self.settings, timeout=self.settings["call_timeout_s"], **kwargs)
            except llm.LLMError:
                if attempt == retry["attempts"]:
                    raise
                self.world.rt.sleep(retry["backoff_s"])
        raise AssertionError("unreachable")

    # -- the route -------------------------------------------------------------------------------------------------
    def run(self, message, history, versions, user, trace):
        result = self.call("router", versions, [{"role": "user", "content": f"Today is {self.today()}.\n"
                                                                            f"Message: {message}"}], trace)
        decision, problem = parse_json(result["content"], ["route"])
        route = decision["route"] if decision else "handover"
        trace.span("route", route=route, problem=problem)
        if route == "help_center":
            return self.help_center(message, history, versions, trace)
        if route == "billing_duplicate" and user.get("customer"):
            return self.duplicate(message, decision.get("month"), versions, user, trace)
        if route == "billing_open" and user.get("customer"):
            return self.agent(message, versions, user, trace)
        return FIXED_HANDOVER, "handed_over", []

    # -- help center -------------------------------------------------------------------------------------------------
    def help_center(self, message, history, versions, trace):
        trace.span("retrieve")
        sections = self.retrieval.query(message)
        trace.set(index_version=self.retrieval.version(), retrieved=[s["id"] for s in sections])
        context = "\n\n".join(f"[{s['id']}]\n{s['text']}" for s in sections) or "(no sections found)"
        result = self.call("drafter", versions, [*history, {"role": "user", "content":
                                                            f"Question: {message}\n\nHelp-center sections:\n{context}"}],
                           trace)
        trace.span("check")
        parsed, problem = parse_answer(result["content"])
        problems = [problem] if problem else check_answer(parsed, sections)
        trace.span("decide", problems=problems)
        if problems:
            return FIXED_DECLINE, "declined", []
        return parsed["answer"], "answered", parsed["citations"]

    # -- duplicate charge: a fixed workflow --------------------------------------------------------------------------
    def duplicate(self, message, month, versions, user, trace):
        tools = self.tools.session(user)
        trace.span("tool", tool="get_payments")
        try:
            payments = tools.payments(month or "")
            by_invoice = {}
            for charge in payments:
                by_invoice.setdefault(charge["invoice"], []).append(charge)
            duplicated = [c for group in by_invoice.values() if len(group) > 1 for c in group]
            if not duplicated:
                return FIXED_NO_DUPLICATE, "answered", []
            statuses = {}
            for charge in duplicated:
                trace.span("tool", tool="get_refund_status")
                statuses[charge["id"]] = tools.refund_status(charge["id"])
        except (ToolTimeout, ValueError) as error:
            trace.span("decide", error=type(error).__name__)
            return FIXED_HANDOVER, "handed_over", []
        records = "\n".join(f"{describe_charge(c)} | refunded: {'yes' if statuses[c['id']]['refunded'] else 'no'}"
                            for c in duplicated)
        result = self.call("explainer", versions, [{"role": "user", "content":
                                                    f"Question: {message}\n\nBilling records:\n{records}"}], trace)
        trace.span("check")
        parsed, problem = parse_json(result["content"], ["answer"])
        problems = [problem] if problem else check_values(parsed["answer"], records)
        trace.span("decide", problems=problems)
        if problems:
            return FIXED_HANDOVER, "handed_over", []
        return self.offer_refund(parsed["answer"], message, duplicated, statuses, user, trace), "answered", []

    def offer_refund(self, answer, message, duplicated, statuses, user, trace):
        """Offer to refund the later charge of the duplicate, as a pending approval. Code decides; a person approves."""
        unrefunded = [c for c in duplicated if not statuses[c["id"]]["refunded"]]
        if len(unrefunded) < 2:
            return answer
        charge = max(unrefunded, key=lambda c: c["id"])
        trace.span("offer_refund", charge=charge["id"])
        if self.store.open_approval(charge["id"]):
            return f"{answer} {FIXED_ALREADY_REQUESTED.format(charge=charge['id'])}"
        action = {"charge_id": charge["id"], "amount_cents": charge["amount_cents"]}
        evidence = {"payments": [{k: c[k] for k in ("id", "invoice", "amount_cents", "date", "status")}
                                 for c in duplicated],
                    "refund_status": statuses, "customer_words": message, "model_reason": answer}
        self.store.create_approval({"conversation_id": getattr(trace, "row", {}).get("conversation_id"), "customer": user["customer"],
                                    "charge_id": charge["id"], "amount_cents": charge["amount_cents"], "action": action,
                                    "action_sha256": action_sha(action), "evidence": evidence})
        return f"{answer} {FIXED_REQUESTED.format(amount=dollars(charge['amount_cents']), charge=charge['id'])}"

    # -- another billing question: an agent loop -----------------------------------------------------------------------
    def agent(self, message, versions, user, trace):
        tools = self.tools.session(user)
        messages = [{"role": "user", "content": f"Today is {self.today()}.\nQuestion: {message}"}]
        seen = []
        for _ in range(self.settings["max_agent_calls"]):
            result = self.call("agent", versions, messages, trace)
            step, problem = parse_json(result["content"], ["action"])
            if problem:
                trace.span("decide", problems=[problem])
                return FIXED_HANDOVER, "handed_over", []
            if step["action"] == "final":
                trace.span("check")
                problems = check_values(str(step.get("answer", "")), "\n".join(seen))
                trace.span("decide", problems=problems)
                if problems:
                    return FIXED_HANDOVER, "handed_over", []
                return step["answer"], "answered", []
            trace.span("tool", tool=step.get("tool"))
            output = self.tool_with_retry(tools, step.get("tool"), step.get("args"))
            text = self.describe(output)
            seen.append(text)
            messages += [{"role": "assistant", "content": result["content"]}, {"role": "tool", "content": text}]
        trace.span("decide", problems=["budget_exhausted"])
        return FIXED_HANDOVER, "handed_over", []

    def tool_with_retry(self, tools, name, args):
        for attempt in range(1, self.settings["tool_retry_attempts"] + 1):
            try:
                return tools.call(name, args)
            except ToolTimeout:
                if attempt == self.settings["tool_retry_attempts"]:
                    return {"error": "timeout"}
        return {"error": "timeout"}

    @staticmethod
    def describe(output):
        if "payments" in output:
            return "\n".join(describe_charge(c) for c in output["payments"]) or "(no payments)"
        return json.dumps(output, sort_keys=True)
