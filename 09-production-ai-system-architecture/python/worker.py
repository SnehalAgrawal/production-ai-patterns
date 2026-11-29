"""A worker: leases a job and runs it through the same orchestration, gateway and tools as the request path.

    python worker.py <scenario dir> --id w1 --once     one job, then exit (used by the crash scenarios)
    python worker.py <scenario dir> --id w1 --drain    until no job is available now
    python worker.py <scenario dir> --id w1 --loop     poll every second (with python edge.py serve)

A crash point (environment variable CRASH_AT) exits the process with code 70 without cleanup.
"""

import argparse
import sys
import time

from common import Env, crash_point
from gateway import QuotaDeferred
from jobs import LeaseLost
from observe import JOB_ERRORS, Trace, error_type
from service import Service
from tools import BillingRejected, BillingUnavailable, KeyReused

# Unknown errors are retried within the attempt limit (PROTOCOL-ADDENDUM.md); a deterministic run failure
# such as internal_error is retried the same way.
RETRYABLE_RUN_FAILURES = {"model_unavailable", "rate_limited", "deadline_exceeded", "internal_error"}


def classify(exc):
    """(error code, retryable, exception type) for an exception raised while running a job. Codes, never messages."""
    if isinstance(exc, BillingUnavailable):
        return "billing_unavailable", True, error_type(exc)
    if isinstance(exc, KeyReused):
        return "key_reused", False, error_type(exc)
    if isinstance(exc, BillingRejected):
        code = exc.args[0] if exc.args and exc.args[0] in JOB_ERRORS else "internal_error"
        return code, False, error_type(exc)
    return "internal_error", True, error_type(exc)


class Worker:
    def __init__(self, env, service, worker_id):
        self.env = env
        self.service = service
        self.id = worker_id
        self.jobs = service.jobs

    def lease(self):
        job = self.jobs.lease(self.id)
        if job is not None:
            crash_point("worker.after_lease")
        return job

    def run_once(self):
        job = self.lease()
        if job is None:
            return None
        try:
            if job["kind"] == "batch_ticket":
                return self.run_ticket(job)
            if job["kind"] == "execute_refund":
                plan = self.prepare(job)
                if plan is None:
                    return self.jobs.get(job["id"])
                result = self.perform(job, plan)
                if result is None:
                    return self.jobs.get(job["id"])
                return self.finish(job, result)
            raise ValueError("unknown job kind")
        except LeaseLost:
            return self.jobs.get(job["id"])  # another worker holds the job now; its record is theirs
        except Exception as e:  # an unknown error: a failed attempt, retried within the limit
            code, retryable, kind = classify(e)
            self._failed(job, code, retryable, kind)
            return self.jobs.get(job["id"])

    # batch tickets ----------------------------------------------------------------------------------
    def run_ticket(self, job):
        request_id = self.service.store.next_id("request", "req")
        trace = Trace(self.env, self.service.store, self.service.logger, request_id)
        trace.step("worker", "job_started", {"job_id": job["id"], "attempt": job["attempts"], "worker": self.id},
                   log={"job_id": job["id"], "attempt": job["attempts"], "worker": self.id})
        p = job["payload"]
        try:
            out = self.service.chat(p["customer"], None, p["question"], trace, workload="batch", job_id=job["id"])
        except QuotaDeferred as e:
            self.jobs.defer(job["id"], self.id, e.retry_at)
            return self.jobs.get(job["id"])
        if out["status"] == "failed" and out["reason"] in RETRYABLE_RUN_FAILURES:
            self.jobs.fail(job["id"], self.id, out["reason"], retryable=True)
        else:
            self.jobs.complete(job["id"], self.id, {"run_id": out["run_id"], "status": out["status"],
                                                     "draft": out["reply"]})
        return self.jobs.get(job["id"])

    # refunds: prepare (checks at execution), perform (billing), finish (mark the job) ----------------
    def _approval(self, job):
        return self.service.approval(job["payload"]["approval_id"])

    def _failed(self, job, code, retryable, kind=None):
        # On the dead letter, the service's hook marks the approval execution_failed in the same transaction.
        self.jobs.fail(job["id"], self.id, code, retryable, error_type=kind)

    def prepare(self, job):
        approval = self._approval(job)
        if approval["status"] not in ("approved", "execution_failed"):
            self._failed(job, "approval_not_approved", retryable=False)
            return None
        try:
            return self.service.tools.prepare_refund(approval)
        except Exception as e:
            self._failed(job, *classify(e))
        return None

    def perform(self, job, plan):
        try:
            return self.service.tools.perform_refund(self._approval(job), plan)
        except Exception as e:
            self._failed(job, *classify(e))
        return None

    def finish(self, job, result):
        crash_point("worker.before_complete")  # billing answered; nothing in app.db has changed yet
        self.service.finish_refund(job, self.id, result)  # job succeeded + approval executed, one transaction
        return self.jobs.get(job["id"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("directory")
    p.add_argument("--id", default="w1")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--drain", action="store_true")
    mode.add_argument("--loop", action="store_true")
    p.add_argument("--real-clock", action="store_true")
    a = p.parse_args()
    env = Env(a.directory, real_clock=a.real_clock)
    worker = Worker(env, Service(env), a.id)
    if a.once:
        worker.run_once()
        return 0
    while True:
        job = worker.run_once()
        if job is None:
            if not a.loop:
                return 0
            time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
