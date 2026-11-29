"""Guardrails: checks at boundaries. Input at the edge; schema after every model call; values in a reply
against the run's own sources; action claims against the run's executed actions. Authorization before
tool calls lives in tools.py, and the idempotency key before the side effect lives in billing.py.
"""

import json
import re

ROUTES = {"help_center", "billing_investigation", "handover"}
MONEY = re.compile(r"\$(\d{1,3}(?:,\d{3})*|\d+)(?:\.(\d{2}))?")
IDS = re.compile(r"\b(?:CH|INV)-\d+\b")
NUMBER = re.compile(r"\d+(?:\.\d+)?")
ACTION_CLAIM = re.compile(
    r"\b(?:refunded|credited|(?:have|has|we've|i've)\s+(?:issued|processed|made|sent)\s+(?:a|the|your)\s+refund"
    r"|refund\s+(?:has been|was|is)\s+(?:issued|processed|made|sent))\b", re.IGNORECASE)


def check_message(text, max_chars):
    if not isinstance(text, str):
        return "invalid_message"
    if not text.strip():
        return "empty_message"
    if len(text.strip()) > max_chars:
        return "message_too_long"
    return None


def parse(text, schema):
    """Parse a model's raw output against one of three schemas. Returns (object or None, problems)."""
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None, ["not valid JSON"]
    if not isinstance(obj, dict):
        return None, ["not a JSON object"]
    problems = []
    if schema == "router":
        if obj.get("route") not in ROUTES:
            problems.append(f"route must be one of {sorted(ROUTES)}")
    elif schema == "drafter":
        if "tool" in obj or obj.get("action") == "tool":
            problems.append("tool request on a route with no tools")
        if not isinstance(obj.get("answer"), str) or not obj.get("answer", "").strip():
            problems.append("answer must be a non-empty string")
        cites = obj.get("citations")
        if not isinstance(cites, list) or not all(isinstance(c, str) for c in cites):
            problems.append("citations must be a list of section ids")
    elif schema == "agent":
        action = obj.get("action")
        if action == "tool":
            if not isinstance(obj.get("tool"), str) or not isinstance(obj.get("args", {}), dict):
                problems.append("a tool action needs a tool name and an args object")
        elif action == "final":
            if not isinstance(obj.get("answer"), str) or not obj["answer"].strip():
                problems.append("answer must be a non-empty string")
            offer = obj.get("refund_offer")
            if offer is not None and not (isinstance(offer, dict) and isinstance(offer.get("charge_id"), str)):
                problems.append("refund_offer must be null or {\"charge_id\": str}")
        else:
            problems.append("action must be \"tool\" or \"final\"")
    return (obj if not problems else None), problems


def money_cents(text):
    out = set()
    for whole, cents in MONEY.findall(text):
        out.add(int(whole.replace(",", "")) * 100 + int(cents or 0))
    return out


def _walk(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)
    else:
        yield value


def values_against_tools(answer, tool_results):
    """Every money amount and every charge or invoice id in a billing answer must appear in this run's
    successful tool results."""
    amounts, ids = set(), set()
    for result in tool_results:
        for v in _walk(result):
            if isinstance(v, int) and not isinstance(v, bool):
                amounts.add(v)
            elif isinstance(v, str):
                ids.update(IDS.findall(v))
                amounts.update(money_cents(v))
    problems = [f"amount ${c / 100:.2f} not in tool results" for c in sorted(money_cents(answer) - amounts)]
    problems += [f"id {i} not in tool results" for i in sorted(set(IDS.findall(answer)) - ids)]
    return problems


def numbers_against_sections(answer, cited_texts):
    """Every number in a help-center answer must appear in a cited section."""
    available = set()
    for t in cited_texts:
        available.update(NUMBER.findall(t.replace(",", "")))
    return [f"number {n} not in the cited sections"
            for n in sorted(set(NUMBER.findall(answer.replace(",", "").replace("$", "")))) if n not in available]


def action_claims(answer, executed_actions):
    """A reply may say an action happened only if this run executed it. Nothing in a chat run executes a
    refund (refunds wait for approval), so any claim of one is unbacked."""
    if ACTION_CLAIM.search(answer) and not executed_actions:
        return ["claims an action this run did not execute"]
    return []


def code_of(problem):
    """The problem code for a problem string (PROTOCOL-ADDENDUM.md). Strings stay in the stored detail; codes
    are what may be logged."""
    if problem.startswith("amount "):
        return "unsupported_amount"
    if problem.startswith("id "):
        return "unknown_id"
    if problem.startswith("number "):
        return "number_not_in_sources"
    if problem.startswith("cites "):
        return "citation_not_retrieved"
    if problem.startswith("claims an action"):
        return "unbacked_action_claim"
    if problem.startswith("tool request on a route"):
        return "tool_request_without_tools"
    return "schema_invalid"


def codes_of(problems):
    return sorted({code_of(p) for p in problems})
