"""The tool layer: where a model's request becomes a call to a business system, after deciding whether it
is allowed. Identity comes from the session, never from the arguments; every charge is checked for
ownership; each route has its own tools; a refund becomes a pending approval, and only an approved one is
executed, with an idempotency key. This is the only module that talks to billing (test_architecture.py).
"""

import hashlib
import json
import re

from billing import Billing, BillingRejected, BillingUnavailable, KeyReused  # noqa: F401  (re-exported for the worker)
from observe import args_fingerprint
from store import OPEN_APPROVAL_STATUSES

TOOL_SCHEMAS = {
    "get_payments": {"args": {"month": "YYYY-MM"}, "returns": "the customer's charges in that month"},
    "get_refund_status": {"args": {"charge_id": "string"}, "returns": "whether the charge has been refunded"},
    "offer_refund": {"args": {"charge_id": "string"}, "returns": "a pending approval (orchestration only)"},
}
TOOL_SCHEMA_VERSION = "tools-" + hashlib.sha256(json.dumps(TOOL_SCHEMAS, sort_keys=True).encode()).hexdigest()[:12]
ROUTE_TOOLS = {"help_center": set(), "billing_investigation": {"get_payments", "get_refund_status"}}


def money(cents):
    return f"${cents / 100:.2f}"


def fingerprint(action):
    return hashlib.sha256(json.dumps(action, sort_keys=True).encode()).hexdigest()[:16]


class Tools:
    def __init__(self, env, store):
        self.env = env
        self.store = store
        self.billing = Billing(env)
        store.register("tool_schema", TOOL_SCHEMA_VERSION, TOOL_SCHEMA_VERSION)

    def call(self, customer, route, name, args, trace):
        """Run one tool the model asked for. Returns {"ok": True, "result": ...} or {"ok": False, "error": code}."""
        result = self._call(customer, route, name, args)
        trace.step("tools", name, {"ok": result["ok"], "error": result.get("error")},
                   {"args": args, "result": result.get("result")},
                   log={"tool": name if name in TOOL_SCHEMAS else "unknown", "ok": result["ok"],
                        "error": result.get("error"), **args_fingerprint(args)})
        return result

    def _call(self, customer, route, name, args):
        if name not in ROUTE_TOOLS.get(route, set()):
            return {"ok": False, "error": "tool_not_allowed"}
        if not isinstance(args, dict):
            return {"ok": False, "error": "invalid_arguments"}
        if "customer" in args or "customer_id" in args:
            return {"ok": False, "error": "argument_provenance"}  # identity comes from the session
        if set(args) != set(TOOL_SCHEMAS[name]["args"]):
            return {"ok": False, "error": "invalid_arguments"}
        if name == "get_payments":
            if not re.fullmatch(r"\d{4}-\d{2}", str(args["month"])):
                return {"ok": False, "error": "invalid_arguments"}
            rows = self.billing.payments(customer, args["month"])
            return {"ok": True, "result": [{"charge_id": r["id"], "invoice": r["invoice"], "amount": money(r["amount_cents"]),
                                            "amount_cents": r["amount_cents"], "date": r["date"], "status": r["status"]}
                                           for r in rows]}
        if name == "get_refund_status":
            charge = self.billing.charge(str(args["charge_id"]))
            if charge is None or charge["customer"] != customer:
                return {"ok": False, "error": "not_owned"}  # the same answer whether or not it exists
            return {"ok": True, "result": {"charge_id": charge["id"],
                                           "refunded": bool(self.billing.refunds_for(charge["id"]))}}
        return {"ok": False, "error": "tool_not_allowed"}

    # refunds: offered in a run, executed by a worker after approval -------------------------------
    def offer_refund(self, customer, run_id, charge_id, trace):
        """Offer a refund for a charge. Checked in order (PROTOCOL-ADDENDUM-2.md):
        1 not the customer's charge -> refused; 2 an open approval exists -> that approval, with its real status;
        3 billing already holds a refund -> refused; 4 otherwise -> a new approval.

        Open approvals are read before billing: a refund commits in billing before its approval leaves the open
        set, so an approval found closed means billing's refund is already visible. The rule binds one charge id."""
        out = self._offer(customer, run_id, charge_id)
        trace.step("tools", "offer_refund",
                   {"charge_id": charge_id, "ok": out["ok"], "error": out.get("error"), "outcome": out["outcome"],
                    "approval_id": out.get("approval_id"), "approval_status": out.get("approval_status"),
                    "amount_cents": out.get("amount_cents")},
                   log={"tool": "offer_refund", "ok": out["ok"], "error": out.get("error"),
                        "offer_outcome": out["outcome"], "approval_id": out.get("approval_id"),
                        "duplicate": out["outcome"].startswith("duplicate_")})
        return out

    def _offer(self, customer, run_id, charge_id):
        charge = self.billing.charge(charge_id)
        if charge is None or charge["customer"] != customer:
            return {"ok": False, "error": "not_owned", "outcome": "refused_not_owned"}
        existing = self._open_approval(charge_id)
        if existing is None and self.billing.refunds_for(charge_id):
            return {"ok": False, "error": "already_refunded", "outcome": "refused_already_refunded"}
        if existing is None:
            action = {"type": "refund", "customer": customer, "charge_id": charge_id, "amount_cents": charge["amount_cents"]}
            approval_id = self.store.next_id("approval", "apr")
            cur = self.store.db.execute(
                "INSERT INTO approvals (id, run_id, customer, charge_id, amount_cents, fingerprint, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?) ON CONFLICT DO NOTHING",
                (approval_id, run_id, customer, charge_id, charge["amount_cents"], fingerprint(action), self.env.clock.now()))
            if cur.rowcount == 1:
                return {"ok": True, "outcome": "created", "approval_id": approval_id, "approval_status": "pending",
                        "amount_cents": charge["amount_cents"]}
            existing = self._open_approval(charge_id)  # another offer won the index between our read and insert
        outcome = {"pending": "duplicate_pending", "approved": "duplicate_approved",
                   "execution_failed": "duplicate_unresolved"}[existing["status"]]
        return {"ok": True, "outcome": outcome, "approval_id": existing["id"], "approval_status": existing["status"],
                "amount_cents": existing["amount_cents"]}

    def _open_approval(self, charge_id):
        marks = ", ".join("?" for _ in OPEN_APPROVAL_STATUSES)
        row = self.store.db.execute(f"SELECT * FROM approvals WHERE charge_id = ? AND status IN ({marks})",
                                    (charge_id, *OPEN_APPROVAL_STATUSES)).fetchone()
        return dict(row) if row else None

    def prepare_refund(self, approval):
        """Checks at execution, against current records. Under the `lookup` design, also skips the call if
        billing already holds a refund for the charge."""
        charge = self.billing.charge(approval["charge_id"])
        if charge is None or charge["customer"] != approval["customer"]:
            raise BillingRejected("not_owned")
        if self.env.settings["refund_safety"] == "lookup":
            existing = self.billing.refunds_for(approval["charge_id"])
            if existing:
                return {"skip": True, "refund_id": existing[0]["id"]}
        return {"skip": False}

    def perform_refund(self, approval, plan):
        if plan["skip"]:
            return {"refund_id": plan["refund_id"], "replayed": False, "skipped": True}
        key = f"refund:{approval['id']}" if self.env.settings["refund_safety"] == "key" else None
        out = self.billing.refund(approval["charge_id"], approval["amount_cents"], idempotency_key=key)
        return {**out, "skipped": False}
