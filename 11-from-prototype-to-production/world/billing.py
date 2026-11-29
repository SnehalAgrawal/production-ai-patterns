"""A stand-in billing system: the system of record for charges and refunds.

Adapted from 09-production-ai-system-architecture/python/billing.py, with the same rules but held in memory: the
virtual-time runtime runs one task at a time, and each operation below completes without waiting in the middle,
so each one is atomic.

- Refunds may carry an idempotency key, enforced in the refund's own operation: a repeat of the same key and the
  same request returns the first result, marked replayed; the same key with a different request is refused.
- A stand-in rule chosen for the demo, as in 09: refunds per charge are not capped at the amount charged, so a
  repeated refund shows up as a second row instead of a rejection.

Every call is logged, with its arguments, in billing's own log. Faults: a method can be slow for its next call,
and the next refund can commit and then time out (its result is lost on the way back: the caller can't tell
whether it happened).
"""

import hashlib
import json


class BillingTimeout(Exception):
    pass


class KeyReused(Exception):
    pass


class Billing:
    def __init__(self, rt, settings, world_data):
        self.rt = rt
        self.latency = settings["latency_s"]
        self.charges = {c["id"]: dict(c) for c in world_data["charges"]}
        self.refunds = []
        self.keys = {}
        self.log = []
        self.slow_next = {}
        self.commit_then_timeout_next = False

    # -- faults ----------------------------------------------------------------------------------------------------
    def slow(self, method, latency):
        self.slow_next[method] = float(latency)

    # -- the API ---------------------------------------------------------------------------------------------------
    def payments(self, customer, month, timeout=None):
        self._wait("payments", timeout, customer=customer, month=month)
        rows = [c for c in self.charges.values() if c["customer"] == customer and c["date"].startswith(month)]
        return [dict(r) for r in sorted(rows, key=lambda r: r["id"])]

    def refund_status(self, charge_id, timeout=None):
        self._wait("refund_status", timeout, charge_id=charge_id)
        held = [r for r in self.refunds if r["charge_id"] == charge_id]
        return {"charge_id": charge_id, "refunded": bool(held), "refund_ids": [r["id"] for r in held]}

    def refund(self, charge_id, amount_cents, key=None, timeout=None):
        latency = self._latency("refund")
        if timeout is not None and latency > timeout:
            self._record("refund", outcome="timeout_before_commit", charge_id=charge_id, key=key)
            self.rt.sleep(timeout)
            raise BillingTimeout("refund timed out")
        self.rt.sleep(latency)
        request_sha = hashlib.sha256(json.dumps([charge_id, amount_cents]).encode()).hexdigest()
        if key is not None and key in self.keys:
            first = self.keys[key]
            if first["request_sha"] != request_sha:
                self._record("refund", outcome="key_reused", charge_id=charge_id, key=key)
                raise KeyReused(key)
            self._record("refund", outcome="replayed", charge_id=charge_id, key=key)
            return dict(first["result"], replayed=True)
        refund = {"id": f"RF-{len(self.refunds) + 1:04d}", "charge_id": charge_id, "amount_cents": amount_cents,
                  "key": key, "at": self.rt.now()}
        self.refunds.append(refund)
        result = {"refund_id": refund["id"], "charge_id": charge_id, "amount_cents": amount_cents}
        if key is not None:
            self.keys[key] = {"request_sha": request_sha, "result": result}
        self._record("refund", outcome="committed", charge_id=charge_id, key=key)
        if self.commit_then_timeout_next:
            self.commit_then_timeout_next = False
            self.rt.sleep(timeout if timeout is not None else 30.0)
            raise BillingTimeout("refund response lost after commit")
        return dict(result, replayed=False)

    # -- helpers ---------------------------------------------------------------------------------------------------
    def _latency(self, method):
        slow = self.slow_next.pop(method, None)
        return self.latency if slow is None else slow

    def _wait(self, method, timeout, **args):
        latency = self._latency(method)
        self._record(method, **args)
        if timeout is not None and latency > timeout:
            self.rt.sleep(timeout)
            raise BillingTimeout(f"{method} timed out")
        self.rt.sleep(latency)

    def _record(self, method, **args):
        self.log.append(dict(args, at=self.rt.now(), method=method))
