"""Rebuild a past request from its record and the stores, and check it against the hash taken at send time (V3)."""

import json

from agent import build_request, render_system
from common import load_release, sha_obj


class Unresolvable(Exception):
    pass


def rebuild(record, prompts, tool_defs, help_center, billing, customer, prompt_lookup="hash", use_values=True,
            question=None):
    """Return the rebuilt request.

    prompt_lookup: 'hash' (the content-addressed store) or 'name' (the mutable store).
    use_values: take the date, retrieved text, tool results and message from the record (R2). Otherwise (R1)
    the date comes from the record's timestamp, the text from the index by section id, the tool results from
    billing today, and the message from the conversation store (passed in as `question`)."""
    release = load_release(record["release"])
    if prompt_lookup == "hash":
        template = prompts.by_hash.get(record["prompt_sha256"])
        if template is None:
            raise Unresolvable("prompt hash not in the store")
    else:
        template = prompts.named[record["prompt_name"]]
    if use_values:
        today, context, tool_results, question = (record["date_given"], record["retrieved_text"],
                                                  record["tool_results"], record["user_message"])
    else:
        today = record["at"][:10]
        sections = [help_center.section(record["index_version"], sid) for sid in record["retrieved_section_ids"]]
        if any(s is None for s in sections):
            raise Unresolvable(f"index {record['index_version']} no longer exists")
        context = "\n\n".join(s["text"] for s in sections)
        tool_results = billing.invoices_of(customer)
    tools = []
    for name in sorted(record["definition_sha256"]):
        d = tool_defs.by_hash.get(record["definition_sha256"][name])
        if d is None:
            raise Unresolvable(f"definition of {name} not in the store")
        tools.append(d)
    return build_request(release, render_system(template, today), tools, context, question, tool_results)


def check(record, request, hash_check=True):
    """'match' or 'mismatch: <what>'; with the hash check switched off, 'rebuilt' (nothing is compared)."""
    if not hash_check:
        return "rebuilt"
    if "tool_results" not in record:
        rebuilt_results = json.loads(request["messages"][2]["content"])
        if sha_obj(rebuilt_results) != record["tool_results_sha256"]:
            return "mismatch: tool results differ from the recorded hash"
    if sha_obj(request) != record["request_sha256"]:
        return "mismatch: request hash differs"
    return "match"
