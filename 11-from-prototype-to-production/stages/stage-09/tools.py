"""Tools: the one place that authorizes tool calls and reaches the billing system.

- The customer always comes from the session, never from the model's arguments: a tool refuses any argument it
  doesn't declare, including `customer`.
- A charge id is accepted only if this run already saw it in the customer's own payments (argument provenance).
- The read tools are open to the model. The one tool with a side effect, a refund, is not: code calls it only for
  an approval a person has decided, with an idempotency key that billing enforces.
- Since stage 9, each tenant has its own billing system. The tenant, like the customer, comes from the session: a
  session can only reach its own tenant's billing.
- Billing records are formatted as text for the model, with amounts in dollars, so that the checks can compare the
  reply with exactly what the model was shown.
"""

import re

SCHEMAS = {"get_payments": {"month"}, "get_refund_status": {"charge_id"}}
MONTH = re.compile(r"^\d{4}-\d{2}$")


class ToolTimeout(Exception):
    pass


def dollars(cents):
    return f"${cents / 100:.2f}"


def describe_charge(charge):
    return (f"{charge['id']} | invoice {charge['invoice']} | {dollars(charge['amount_cents'])} | {charge['date']} | "
            f"{charge['status']}")


class Tools:
    def __init__(self, world, settings):
        self.world = world
        self.timeout = settings["tool_timeout_s"]

    def session(self, user):
        return ToolSession(self, user)


class ToolSession:
    """The tools as one run sees them: bound to the session's customer, remembering what the run has seen."""

    def __init__(self, tools, user):
        self.tools = tools
        self.customer = user["customer"]
        self.billing = tools.world.billings[user["tenant"]]
        self.seen_charges = {}

    def call(self, name, args, timeout=None):
        if name not in SCHEMAS:
            return {"error": "unknown_tool"}
        if not isinstance(args, dict):
            return {"error": "invalid_arguments"}
        unknown = sorted(set(args) - SCHEMAS[name])
        if unknown:
            return {"error": "unknown_arguments", "arguments": unknown}
        if set(args) != SCHEMAS[name]:
            return {"error": "missing_arguments"}
        try:
            if name == "get_payments":
                return {"payments": self.payments(args["month"], timeout)}
            return self.refund_status(args["charge_id"], timeout)
        except ValueError as error:
            return {"error": str(error)}

    def payments(self, month, timeout=None):
        if not isinstance(month, str) or not MONTH.match(month):
            raise ValueError("invalid_month")
        try:
            rows = self.billing.payments(self.customer, month,
                                                     timeout=timeout if timeout is not None else self.tools.timeout)
        except Exception as error:
            raise ToolTimeout(type(error).__name__) from error
        for row in rows:
            self.seen_charges[row["id"]] = row
        return rows

    def refund_status(self, charge_id, timeout=None):
        if charge_id not in self.seen_charges:
            raise ValueError("charge_not_seen_in_this_run")
        try:
            return self.billing.refund_status(charge_id,
                                                          timeout=timeout if timeout is not None else self.tools.timeout)
        except Exception as error:
            raise ToolTimeout(type(error).__name__) from error


class RefundUnknown(Exception):
    """The refund's outcome is unknown: billing may or may not have made it."""


class RefundRejected(Exception):
    pass


def execute_refund(world, tenant, charge_id, amount_cents, key, timeout):
    """Called only for an approved refund, never by the model. The same key always means the same refund."""
    from billing import BillingTimeout, KeyReused  # the world's error types

    try:
        return world.billings[tenant].refund(charge_id, amount_cents, key=key, timeout=timeout)
    except BillingTimeout as error:
        raise RefundUnknown(str(error)) from error
    except KeyReused as error:
        raise RefundRejected("key_reused") from error
