"""The stand-in model provider: an alias table, two snapshots with written reading rules, configured misreads.

It is not a model. It reads the rendered request with the rules in PROTOCOL.md and answers the refund
question, so that a change in its input (or a configured misread) changes the reply. The record, not
the reply, is what the demo is about.
"""

import json
import re

from common import days_between, load

DATE_RE = re.compile(r"Today's date: (\d{4}-\d{2}-\d{2})")
PROMPT_WINDOW_RE = re.compile(r"Annual renewals can't be refunded after (\d+) days\.")
TEXT_WINDOW_RE = re.compile(r"within (\d+) days of purchase")
PURCHASE_FIELD_RE = re.compile(r"`(\w+)` is the purchase date")
INVOICE_RE = re.compile(r"INV-\d+")


class Provider:
    def __init__(self, alias_move_at=None):
        cfg = load("provider.json")
        self.aliases = cfg["aliases"]
        self.snapshots = cfg["snapshots"]
        self.misreads = set(cfg["misread_request_ids"])
        self.alias_move_at = alias_move_at  # ISO timestamp; None means the alias never moves
        self.calls = []

    def resolve(self, model_id, at):
        if model_id in self.aliases:
            moved = self.alias_move_at is not None and at >= self.alias_move_at
            return self.aliases[model_id]["after" if moved else "before"]
        if model_id not in self.snapshots:
            raise ValueError(f"unknown model {model_id}")
        return model_id

    def complete(self, request, request_id, at):
        """request: the rendered request (dict). request_id and at are transport metadata, not part of it."""
        snapshot = self.resolve(request["model"], at)
        self.calls.append({"request_id": request_id, "model_requested": request["model"], "model_returned": snapshot})
        return {"model": snapshot, "reply": self._answer(request, snapshot, request_id)}

    def _answer(self, request, snapshot, request_id):
        system = request["system"]
        today = DATE_RE.search(system).group(1)
        context = request["context"]
        prompt_window = PROMPT_WINDOW_RE.search(system)
        window = int(prompt_window.group(1)) if prompt_window else int(TEXT_WINDOW_RE.search(context).group(1))
        get_invoices = next(t for t in request["tools"] if t["name"] == "get_invoices")
        field = "issued"
        if self.snapshots[snapshot]["purchase_field"] == "from_description" and request_id not in self.misreads:
            named = PURCHASE_FIELD_RE.search(get_invoices["description"])
            if named:
                field = named.group(1)
        question = next(m["content"] for m in request["messages"] if m["role"] == "user")
        invoice_id = INVOICE_RE.search(question).group(0)
        tool_message = next(m for m in request["messages"] if m["role"] == "tool")
        invoice = next(i for i in json.loads(tool_message["content"]) if i["id"] == invoice_id)
        purchase = invoice[field]
        n = days_between(purchase, today)
        if invoice["status"] == "paid" and n <= window:
            return (f"Yes: {invoice_id} was paid on {purchase}, {n} days ago, and refunds are possible "
                    f"within {window} days of purchase.")
        return (f"No: {invoice_id} was paid on {purchase}, {n} days ago; refunds are possible "
                f"within {window} days of purchase.")
