"""Stand-in services: prompt stores, tool definitions, a tool server, billing, the help center."""

import copy
import re

from common import definition_hash, load, load_index, tool_list_hash


class PromptStores:
    """by_hash never changes. named is mutable: an edit in place keeps the name and changes the text."""

    def __init__(self):
        data = load("prompts.json")
        self.by_hash = dict(data["by_hash"])
        self.named = dict(data["named"])
        self.edited_support_v7 = data["edited_support_v7"]

    def edit_in_place(self, name, new_hash):
        self.named[name] = self.by_hash[new_hash]


class ToolDefinitions:
    """Every tool definition ever served, addressed by its definition hash."""

    def __init__(self):
        data = load("tools.json")
        self.toolsets = data["toolsets"]
        self.variants = data["variants"]
        self.by_hash = {}
        for defs in self.toolsets.values():
            for d in defs:
                self.by_hash[definition_hash(d)] = d
        for d in self.variants.values():
            self.by_hash[definition_hash(d)] = d

    def toolset(self, name):
        return copy.deepcopy(self.toolsets[name])


class Billing:
    """The system of record for invoices and refunds."""

    def __init__(self, invoice_overrides=None):
        world = load("world.json")
        self.invoices = copy.deepcopy(world["invoices"])
        for field, value in (invoice_overrides or {}).items():
            self.invoices["INV-1007"][field] = value
        self.refunds = []

    def invoices_of(self, customer):
        return [dict(id=k, kind=v["kind"], issued=v["issued"], paid=v["paid"], status=v["status"])
                for k, v in sorted(self.invoices.items()) if v["customer"] == customer]

    def refund(self, customer, invoice_id, amount, via_tool, approval_id):
        self.refunds.append({"customer": customer, "invoice": invoice_id, "amount": amount, "tool": via_tool,
                             "approval": approval_id})


class ToolServer:
    """A stand-in for the MCP server `billing-tools`: it serves definitions and reports a version string."""

    def __init__(self, definitions, reported_version, billing):
        self.definitions = definitions
        self.reported_version = reported_version
        self.billing = billing

    def list_tools(self):
        return {"server_version": self.reported_version, "tools": copy.deepcopy(self.definitions)}

    def call(self, name, customer, args):
        if name == "get_invoices":
            return self.billing.invoices_of(customer)
        raise ValueError(f"unknown tool {name}")

    def replace(self, definition):
        self.definitions = [definition if d["name"] == definition["name"] else d for d in self.definitions]


class HelpCenter:
    """Index versions; a live pointer that moves when the help center is rebuilt."""

    def __init__(self, live):
        self.indexes = {v: load_index(v) for v in ("kb-2026-11-20", "kb-2026-11-24")}
        self.live = live

    def delete(self, version):
        del self.indexes[version]

    def section(self, version, section_id):
        if version not in self.indexes:
            return None
        return next((s for s in self.indexes[version]["sections"] if s["id"] == section_id), None)

    def search(self, query, version=None, top_k=1):
        version = version or self.live
        terms = set(re.findall(r"[a-z]+", query.lower()))
        scored = []
        for s in self.indexes[version]["sections"]:
            words = set(re.findall(r"[a-z]+", (s["title"] + " " + s["text"]).lower()))
            stems = {w.rstrip("s") for w in words}
            score = sum(1 for t in terms if t in words or t.rstrip("s") in stems)
            scored.append((-score, s["id"], s))
        scored.sort(key=lambda x: (x[0], x[1]))
        return version, [s for _, _, s in scored[:top_k]]


def served_hashes(definitions):
    return ({d["name"]: definition_hash(d) for d in definitions}, tool_list_hash(definitions))
