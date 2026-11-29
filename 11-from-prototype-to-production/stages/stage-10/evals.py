"""Evaluation: a frozen set of labelled questions, run before every release.

A case passes when the reply contains every fact its label lists. The release gate runs the set under the current
versions and under the candidate, and refuses the candidate if any case that passes now would fail. A case whose run
produced no model answer (an error, or a degraded or held reply) is not evaluated; the gate refuses then too, as
incomplete, and lists it separately: it can't vouch for what it couldn't run. The set's
SHA-256 is reported with every run, so a result names the set it came from.

Since stage 9, every case belongs to a tenant and runs as that tenant, and the gate reports and refuses per tenant:
a change that is better on average but worse for one tenant is still refused, and the refusal names the tenant.

The runtime checks ask "is every number in the reply in its sources?". This asks "is the reply right?", which only
labels can answer.
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Evaluator:
    def __init__(self, answer):
        self.answer = answer  # answer(message, versions, tenant) -> reply text
        raw = (HERE / "eval_set.json").read_bytes()
        self.set_sha = hashlib.sha256(raw).hexdigest()
        self.cases = json.loads(raw)["cases"]

    def run(self, versions):
        results = {}
        for case in self.cases:
            reply = self.answer(case["question"], versions, case["tenant"])
            if reply is None:  # no model answer: not evaluated, which is not the same as wrong
                results[case["id"]] = None
                continue
            results[case["id"]] = all(fact in reply.lower() for fact in case["must_contain"])
        return results

    def gate(self, current, candidate):
        before = self.run(current)
        after = self.run(candidate)
        regressions = sorted(k for k in before if before[k] and after[k] is False)
        not_evaluated = sorted(k for k in before if before[k] is None or after[k] is None)
        tenants = {}
        for case in self.cases:
            row = tenants.setdefault(case["tenant"], {"cases": 0, "passed_before": 0, "passed_after": 0,
                                                     "regressions": []})
            row["cases"] += 1
            row["passed_before"] += bool(before[case["id"]])
            row["passed_after"] += bool(after[case["id"]])
            if case["id"] in regressions:
                row["regressions"].append(case["id"])
        return {"eval_set_sha256": self.set_sha, "cases": len(self.cases), "passed_before": sum(1 for v in before.values() if v),
                "passed_after": sum(1 for v in after.values() if v), "regressions": regressions, "not_evaluated": not_evaluated, "by_tenant": tenants,
                "regressed_tenants": sorted(k for k, v in tenants.items() if v["regressions"])}
