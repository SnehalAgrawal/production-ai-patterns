"""The queue: a jobs table in the application database, a local stand-in for a message queue.

- A submit key (unique) makes a repeated submission return the existing job.
- A lease (owner and expiry) gives one worker the job; when it expires, another worker can take it.
- Completing or failing a job requires still holding the lease (a conditional update on the owner's name;
  it is not a per-attempt token, so two workers must not share a name: README, Limits).
- A retryable failure goes back to `queued` after a backoff, until the attempts run out: then `dead_letter`.
- Every path to the dead letter calls `on_dead_letter(db, job, error_code)` inside the transaction that moves
  the job, with that transaction's connection, so the job and whatever the hook updates commit or roll back
  together (PROTOCOL-ADDENDUM.md). The hook must not begin, commit or roll back.
- Errors are stored as codes and exception types, never exception messages.
- A job can run more than once (a worker dies after its side effect, or keeps going past its lease). The
  queue does not prevent that. The receiving system's idempotency key lets it recognize a repeat of the same
  request; it does not stop a different request with the same effect (README, Limits).
"""

import json
from contextlib import contextmanager


class LeaseLost(Exception):
    pass


class Jobs:
    def __init__(self, env, store, on_dead_letter=None):
        self.env = env
        self.db = store.db
        self.store = store
        self.cfg = env.settings["jobs"]
        self.on_dead_letter = on_dead_letter

    @contextmanager
    def transaction(self):
        """A BEGIN IMMEDIATE transaction, or nothing if the caller already holds one on this connection."""
        if self.db.in_transaction:
            yield self.db
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def _event(self, job_id, event, worker=None, detail=None):
        self.db.execute("INSERT INTO job_events (job_id, at, event, worker, detail) VALUES (?, ?, ?, ?, ?)",
                        (job_id, self.env.clock.now(), event, worker, json.dumps(detail, sort_keys=True) if detail else None))

    def get(self, job_id):
        row = self.db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def submit(self, kind, payload, submit_key):
        """Returns (job id, created). A second submission with the same key returns the first job."""
        now = self.env.clock.now()
        existing = self.db.execute("SELECT id FROM jobs WHERE submit_key = ?", (submit_key,)).fetchone()
        if existing:
            return existing["id"], False
        job_id = self.store.next_id("job", "job")
        cur = self.db.execute(
            "INSERT INTO jobs (id, kind, payload, submit_key, status, attempts, max_attempts, available_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, ?, ?) ON CONFLICT(submit_key) DO NOTHING",
            (job_id, kind, json.dumps(payload, sort_keys=True), submit_key, self.cfg["max_attempts"], now, now, now))
        if cur.rowcount == 0:  # lost a race with another submitter
            return self.db.execute("SELECT id FROM jobs WHERE submit_key = ?", (submit_key,)).fetchone()["id"], False
        self._event(job_id, "submitted")
        return job_id, True

    def _dead_letter(self, job_id, error_code, worker=None, error_type=None, owned=True):
        """Inside the caller's transaction: move the job to the dead letter and call the hook."""
        sets = "status = 'dead_letter', lease_owner = NULL, last_error = ?"
        if owned:
            self._owned_update(job_id, worker, sets, (error_code,))
        else:
            self.db.execute(f"UPDATE jobs SET {sets}, updated_at = ? WHERE id = ?", (error_code, self.env.clock.now(), job_id))
        self._event(job_id, "dead_letter", worker=worker, detail={"error": error_code, "error_type": error_type})
        if self.on_dead_letter:
            self.on_dead_letter(self.db, self.get(job_id), error_code)

    def lease(self, worker):
        now = self.env.clock.now()
        with self.transaction():
            while True:
                row = self.db.execute(
                    "SELECT * FROM jobs WHERE (status = 'queued' AND available_at <= ?) "
                    "OR (status = 'running' AND lease_until <= ?) ORDER BY id LIMIT 1", (now, now)).fetchone()
                if row is None:
                    return None
                if row["status"] == "running" and row["attempts"] >= row["max_attempts"]:
                    self._dead_letter(row["id"], "lease_expired_on_last_attempt", owned=False)
                    continue
                if row["status"] == "running":
                    self._event(row["id"], "lease_expired", worker=row["lease_owner"])
                self.db.execute("UPDATE jobs SET status = 'running', attempts = attempts + 1, lease_owner = ?, "
                                "lease_until = ?, updated_at = ? WHERE id = ?",
                                (worker, now + self.cfg["lease_s"], now, row["id"]))
                self._event(row["id"], "leased", worker=worker, detail={"attempt": row["attempts"] + 1})
                job_id = row["id"]
                break
        return self.get(job_id)

    def _owned_update(self, job_id, worker, sets, params):
        cur = self.db.execute(f"UPDATE jobs SET {sets}, updated_at = ? WHERE id = ? AND status = 'running' AND lease_owner = ?",
                              (*params, self.env.clock.now(), job_id, worker))
        if cur.rowcount == 0:
            raise LeaseLost(job_id)

    def complete(self, job_id, worker, result):
        """Mark the job succeeded. Joins the caller's transaction if there is one (service.finish_refund)."""
        try:
            with self.transaction():
                self._owned_update(job_id, worker, "status = 'succeeded', lease_owner = NULL, result = ?",
                                   (json.dumps(result, sort_keys=True),))
                self._event(job_id, "succeeded", worker=worker)
        except LeaseLost:
            if not self.db.in_transaction:
                self._event(job_id, "refused_lease_lost", worker=worker)
            raise

    def fail(self, job_id, worker, error_code, retryable, error_type=None):
        """Returns the job's new status: `queued` (will be retried) or `dead_letter`."""
        with self.transaction():
            job = self.get(job_id)
            if retryable and job["attempts"] < job["max_attempts"]:
                self._owned_update(job_id, worker, "status = 'queued', lease_owner = NULL, available_at = ?, last_error = ?",
                                   (self.env.clock.now() + self.cfg["backoff_s"], error_code))
                self._event(job_id, "retry_scheduled", worker=worker, detail={"error": error_code, "error_type": error_type})
                return "queued"
            self._dead_letter(job_id, error_code, worker=worker, error_type=error_type)
            return "dead_letter"

    def defer(self, job_id, worker, until):
        """Put the job back without using an attempt (the gateway's quota was used up)."""
        with self.transaction():
            self._owned_update(job_id, worker, "status = 'queued', lease_owner = NULL, available_at = ?, attempts = attempts - 1",
                               (until,))
            self._event(job_id, "deferred", worker=worker, detail={"until": until})

    def requeue(self, job_id):
        """An operator's decision: a dead-lettered job gets a fresh set of attempts."""
        with self.transaction():
            cur = self.db.execute("UPDATE jobs SET status = 'queued', attempts = 0, available_at = ?, updated_at = ? "
                                  "WHERE id = ? AND status = 'dead_letter'", (self.env.clock.now(), self.env.clock.now(), job_id))
            if cur.rowcount:
                self._event(job_id, "requeued")
        return bool(cur.rowcount)
