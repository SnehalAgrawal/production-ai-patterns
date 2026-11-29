"""A stand-in billing system: the system of record for charges and refunds, in its own SQLite file with
its own transactions. Nothing else in the demo writes to this database except through these methods.

Refunds enforce idempotency keys in the refund's own transaction, under a unique constraint: a repeat of
the same key and the same request returns the first result, marked replayed; the same key with a
different request is refused.

A stand-in rule, chosen for the demo: total refunds per charge are not capped at the charge's amount.
A real payment processor would refuse a refund above the amount charged. That invariant would turn a
repeated full refund into a rejection, but it does not catch repeated partial refunds, credits or
emails. The stand-in leaves it out so that a repeated side effect shows up as a second row.
"""

import hashlib
import json

from common import connect, crash_point, load_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS charges (
  id TEXT PRIMARY KEY, invoice TEXT, customer TEXT, amount_cents INTEGER, date TEXT, status TEXT,
  disputed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS refunds (
  id TEXT PRIMARY KEY, charge_id TEXT, amount_cents INTEGER, idempotency_key TEXT UNIQUE, request_sha TEXT,
  created_at REAL);
CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, method TEXT, args TEXT);
"""


class BillingUnavailable(Exception):
    """Retryable: nothing was written."""


class BillingRejected(Exception):
    """Not retryable: billing's own rules refuse the request."""


class KeyReused(Exception):
    pass


class Billing:
    def __init__(self, env):
        self.env = env
        self.db = connect(env.billing_db)
        self.db.executescript(SCHEMA)
        if not self.db.execute("SELECT 1 FROM charges LIMIT 1").fetchone():
            self.seed(load_json("world.json"))

    def seed(self, world):
        self.db.execute("BEGIN")
        for c in world["charges"]:
            self.db.execute("INSERT INTO charges (id, invoice, customer, amount_cents, date, status) VALUES (?, ?, ?, ?, ?, ?)",
                            (c["id"], c["invoice"], c["customer"], c["amount_cents"], c["date"], c["status"]))
        self.db.execute("COMMIT")

    def _call(self, method, **args):
        self.db.execute("INSERT INTO calls (at, method, args) VALUES (?, ?, ?)",
                        (self.env.clock.now(), method, json.dumps(args, sort_keys=True)))

    def calls(self, method=None):
        if method:
            return self.db.execute("SELECT COUNT(*) FROM calls WHERE method = ?", (method,)).fetchone()[0]
        return self.db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]

    # reads ----------------------------------------------------------------------------------------
    def payments(self, customer, month):
        self._call("payments", customer=customer, month=month)
        rows = self.db.execute("SELECT * FROM charges WHERE customer = ? AND date LIKE ? ORDER BY id",
                               (customer, month + "-%"))
        return [dict(r) for r in rows]

    def charge(self, charge_id):
        self._call("charge", charge_id=charge_id)
        row = self.db.execute("SELECT * FROM charges WHERE id = ?", (charge_id,)).fetchone()
        return dict(row) if row else None

    def refunds_for(self, charge_id):
        self._call("refunds_for", charge_id=charge_id)
        return [dict(r) for r in self.db.execute("SELECT * FROM refunds WHERE charge_id = ? ORDER BY id", (charge_id,))]

    # the write ------------------------------------------------------------------------------------
    def refund(self, charge_id, amount_cents, idempotency_key=None):
        self._call("refund", charge_id=charge_id, amount_cents=amount_cents, key=idempotency_key)
        unavailable_first = self.env.settings.get("billing_faults", {}).get("refund_unavailable_first", 0)
        if self.calls("refund") <= unavailable_first:
            raise BillingUnavailable("billing is unavailable")
        request_sha = hashlib.sha256(json.dumps([charge_id, amount_cents]).encode()).hexdigest()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if idempotency_key is not None:
                prior = self.db.execute("SELECT * FROM refunds WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
                if prior is not None:
                    if prior["request_sha"] != request_sha:
                        raise KeyReused(idempotency_key)
                    self.db.execute("COMMIT")
                    return {"refund_id": prior["id"], "replayed": True}
            charge = self.db.execute("SELECT * FROM charges WHERE id = ?", (charge_id,)).fetchone()
            if charge is None:
                raise BillingRejected("no_such_charge")
            if charge["disputed"]:
                raise BillingRejected("charge_disputed")
            n = self.db.execute("SELECT COUNT(*) FROM refunds").fetchone()[0] + 1
            refund_id = f"RF-{n:04d}"
            self.db.execute("INSERT INTO refunds (id, charge_id, amount_cents, idempotency_key, request_sha, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (refund_id, charge_id, amount_cents, idempotency_key, request_sha, self.env.clock.now()))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        crash_point("billing.after_commit")  # committed; the caller never hears back
        return {"refund_id": refund_id, "replayed": False}

    # harness helpers (scenarios only) -------------------------------------------------------------
    def set_disputed(self, charge_id):
        self.db.execute("UPDATE charges SET disputed = 1 WHERE id = ?", (charge_id,))

    def refund_rows(self, charge_id=None):
        if charge_id:
            return [dict(r) for r in self.db.execute("SELECT * FROM refunds WHERE charge_id = ? ORDER BY id", (charge_id,))]
        return [dict(r) for r in self.db.execute("SELECT * FROM refunds ORDER BY id")]
