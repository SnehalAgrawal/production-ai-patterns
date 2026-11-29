"""The support assistant's refund-question path, and the three record designs it writes."""

import json

from common import canon, sha, sha_obj
from services import served_hashes


def render_system(template, today):
    return template.replace("{today}", today)


def build_request(release, system, tools, context, question, tool_results):
    """The full rendered request sent to the provider (its SHA-256 is taken at send time)."""
    return {
        "model": release["model"]["id"],
        "settings": release["model"]["settings"],
        "system": system,
        "tools": tools,
        "context": context,
        "messages": [
            {"role": "user", "content": question},
            {"role": "assistant_tool_call", "content": canon({"name": "get_invoices", "arguments": {}})},
            {"role": "tool", "content": json.dumps(tool_results, sort_keys=True)},
        ],
    }


class Agent:
    def __init__(self, prompts, tool_server, help_center, provider):
        self.prompts = prompts
        self.tool_server = tool_server
        self.help_center = help_center
        self.provider = provider

    def handle(self, release, customer, question, today, request_id, at):
        """Answer one question under one release. The prompt is loaded by name (the team's runtime), the tools
        as the server serves them, the index from the live pointer: what actually ran is what gets recorded."""
        template = self.prompts.named[release["prompt"]["name"]]
        system = render_system(template, today)
        listing = self.tool_server.list_tools()
        tools = sorted(listing["tools"], key=lambda d: d["name"])  # the host sends tools in name order
        index_version, sections = self.help_center.search(question, top_k=release["knowledge"]["top_k"])
        context = "\n\n".join(s["text"] for s in sections)
        tool_results = self.tool_server.call("get_invoices", customer, {})
        request = build_request(release, system, tools, context, question, tool_results)
        response = self.provider.complete(request, request_id, at)
        events = {
            "request_id": request_id, "at": at, "release": release, "template": template, "today": today,
            "listing": listing, "index_version": index_version, "sections": sections, "context": context,
            "tool_results": tool_results, "request": request, "response": response, "question": question,
        }
        return response["reply"], records_from(events)


def records_from(ev):
    release = ev["release"]
    per_tool, list_hash = served_hashes(ev["listing"]["tools"])
    r0 = {
        "request_id": ev["request_id"], "at": ev["at"],
        "prompt_name": release["prompt"]["name"],
        "model_requested": release["model"]["id"],
        "reply": ev["response"]["reply"],
    }
    r1 = {
        "request_id": ev["request_id"], "at": ev["at"],
        "release": release["release"],
        "prompt_name": release["prompt"]["name"],
        "prompt_sha256": sha(ev["template"]),
        "model_requested": release["model"]["id"],
        "model_returned": ev["response"]["model"],
        "settings": release["model"]["settings"],
        "tool_server_version": ev["listing"]["server_version"],
        "tool_list_sha256": list_hash,
        "definition_sha256": per_tool,
        "index_version": ev["index_version"],
        "retrieved_section_ids": [s["id"] for s in ev["sections"]],
        "retrieved_sha256": sha(ev["context"]),
        "tool_calls": [{"name": "get_invoices", "arguments_sha256": sha_obj({})}],
        "tool_results_sha256": sha_obj(ev["tool_results"]),
        "request_sha256": sha_obj(ev["request"]),
        "reply_sha256": sha(ev["response"]["reply"]),
        "workflow_commit": release["workflow"]["commit"],
    }
    r2 = dict(r1, date_given=ev["today"], retrieved_text=ev["context"], tool_results=ev["tool_results"],
              user_message=ev["question"], reply=ev["response"]["reply"])
    return {"R0": r0, "R1": r1, "R2": r2}
