"""Compare two records of the same question and say what the record can tell (PROTOCOL.md, "Diagnosis";
PROTOCOL-ADDENDUM-1.md, findings 5 and 6)."""

import json
import re

from common import days_between

IGNORED = {"request_id", "at"}
RELEASE_INPUTS = ["release", "prompt_sha256", "prompt_name", "model_returned", "model_requested", "settings",
                  "tool_list_sha256", "definition_sha256", "tool_server_version", "index_version", "workflow_commit"]
EVIDENCE = ["retrieved_section_ids", "retrieved_sha256", "retrieved_text", "tool_results_sha256", "tool_results",
            "user_message"]
OTHER_INPUTS = ["date_given", "tool_calls"]
TEXT_WINDOW_RE = re.compile(r"within (\d+) days of purchase")
INVOICE_RE = re.compile(r"INV-\d+")


def changed_fields(before, after):
    fields = []
    for key in sorted(set(before) | set(after)):
        if key in IGNORED:
            continue
        if key == "definition_sha256":
            a, b = before.get(key, {}), after.get(key, {})
            fields += [f"definition_sha256.{name}" for name in sorted(set(a) | set(b)) if a.get(name) != b.get(name)]
        elif before.get(key) != after.get(key):
            fields.append(key)
    return fields


def classify(before, after):
    fields = changed_fields(before, after)

    def pick(group):
        return [f for f in fields if f.split(".")[0] in group]

    release, evidence, other = pick(RELEASE_INPUTS), pick(EVIDENCE), pick(OTHER_INPUTS)
    if release:
        verdict = "release input changed"
    elif evidence:
        verdict = "evidence changed"
    elif other:
        verdict = "other recorded input changed"
    else:
        verdict = "no recorded input changed"
    out = {"changed": fields, "classification": verdict, "release_inputs": release, "evidence": evidence,
           "other_inputs": other}
    by_value = [isinstance(r.get("tool_results"), list) for r in (before, after)]
    if all(by_value):
        out["evidence_check"] = [evidence_check(before), evidence_check(after)]
    elif any(by_value):
        out["evidence_check"] = None
        out["evidence_check_skipped"] = "only one of the two records holds the tool results by value"
    elif "tool_results" in before or "tool_results" in after:
        out["evidence_check"] = None
        out["evidence_check_skipped"] = "neither record holds the tool results by value"
    return out


def verdict_of(reply):
    words = re.findall(r"[A-Za-z]+", reply)
    return words[0] if words else ""


def expected_verdict(record):
    """The verdict the help center's rule gives on the recorded evidence (the help-center text, not the prompt).
    Returns None when the evidence can't decide (no window in the text, or the invoice isn't in the results)."""
    window = TEXT_WINDOW_RE.search(record.get("retrieved_text") or "")
    invoice_id = INVOICE_RE.search(record.get("user_message") or "")
    if window is None or invoice_id is None:
        return None
    invoice = next((i for i in record["tool_results"] if i.get("id") == invoice_id.group(0)), None)
    if invoice is None or "paid" not in invoice:
        return None
    ok = invoice.get("status") == "paid" and days_between(invoice["paid"], record["date_given"]) <= int(window.group(1))
    return "Yes" if ok else "No"


def evidence_check(record):
    expected = expected_verdict(record)
    if expected is None:
        return "can't check: the recorded evidence doesn't state a refund window and a payment date"
    return "consistent" if verdict_of(record["reply"]) == expected else "inconsistent"


def summary(result):
    return json.dumps({k: result[k] for k in ("classification", "release_inputs", "evidence")}, sort_keys=True)
