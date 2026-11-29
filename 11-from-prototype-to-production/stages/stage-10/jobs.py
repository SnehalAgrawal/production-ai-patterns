"""The queue of the background path, in the shared store.

- A job (an import) is one row with its progress; each unit of work (one article) is a message.
- A worker leases a message for `lease_s` seconds with a fresh lease token. If the lease expires before the worker
  completes it, the message can be leased again: delivery is at least once, so every consumer must make a second
  delivery harmless.
- Completing or failing a message needs the current lease token: a worker that outlived its lease is refused.
- A failed message is retried after a backoff, up to `max_attempts`, then dead-lettered. Someone has to watch the
  dead letters (GET /admin/imports/{id} shows them).
- Each lease and each completion is one short transaction.
- Since stage 9, a job and each of its messages carry the tenant that submitted it, and the worker acts for that
  tenant: a message never falls back to a default tenant.
"""

import json


class Queue:
    def __init__(self, store, settings):
        self.store = store
        self.settings = settings["jobs"]

    def submit(self, tenant, kind, payloads, submitted_by):
        job_id = self.store.next_id("job")
        now = self.store.now()
        rows = [("INSERT INTO jobs VALUES (?, ?, ?, 'queued', ?, 0, 0, ?, NULL, ?)",
                 (job_id, tenant, kind, len(payloads), now, submitted_by))]
        for i, payload in enumerate(payloads, start=1):
            rows.append(("INSERT INTO messages VALUES (?, ?, ?, ?, 'ready', 0, NULL, NULL, ?, ?, NULL, NULL)",
                         (f"{job_id}-{i:05d}", tenant, job_id, json.dumps(payload), now, now)))
        self.store.tx(rows)
        return job_id

    def lease(self, worker):
        db, now = self.store.db, self.store.now()
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM messages WHERE (status = 'ready' AND available_at <= ?) OR "
                         "(status = 'leased' AND lease_until <= ?) ORDER BY available_at, id LIMIT 1",
                         (now, now)).fetchone()
        if row is None:
            db.execute("COMMIT")
            return None
        attempts = row["attempts"] + 1
        if attempts > self.settings["max_attempts"]:
            db.execute("UPDATE messages SET status = 'dead', last_error = 'lease_expired_on_last_attempt' WHERE id = ?",
                       (row["id"],))
            db.execute("UPDATE jobs SET dead = dead + 1 WHERE id = ?", (row["job_id"],))
            self._finish_job(row["job_id"])
            db.execute("COMMIT")
            return None
        token = f"{worker}:{row['id']}:{attempts}"
        db.execute("UPDATE messages SET status = 'leased', attempts = ?, lease_token = ?, lease_until = ? WHERE id = ?",
                   (attempts, token, now + self.settings["lease_s"], row["id"]))
        db.execute("UPDATE jobs SET status = 'running' WHERE id = ? AND status = 'queued'", (row["job_id"],))
        db.execute("COMMIT")
        return {"id": row["id"], "tenant": row["tenant"], "job_id": row["job_id"], "payload": json.loads(row["payload"]),
                "token": token, "attempts": attempts}

    def complete(self, message):
        db = self.store.db
        db.execute("BEGIN IMMEDIATE")
        changed = db.execute("UPDATE messages SET status = 'done', done_at = ? WHERE id = ? AND status = 'leased' AND "
                             "lease_token = ?", (self.store.now(), message["id"], message["token"])).rowcount
        if changed:
            db.execute("UPDATE jobs SET done = done + 1 WHERE id = ?", (message["job_id"],))
            self._finish_job(message["job_id"])
        db.execute("COMMIT")
        return bool(changed)

    def fail(self, message, error):
        db = self.store.db
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT attempts FROM messages WHERE id = ? AND status = 'leased' AND lease_token = ?",
                         (message["id"], message["token"])).fetchone()
        if row is not None:
            if row["attempts"] >= self.settings["max_attempts"]:
                db.execute("UPDATE messages SET status = 'dead', last_error = ? WHERE id = ?", (error, message["id"]))
                db.execute("UPDATE jobs SET dead = dead + 1 WHERE id = ?", (message["job_id"],))
                self._finish_job(message["job_id"])
            else:
                db.execute("UPDATE messages SET status = 'ready', last_error = ?, available_at = ? WHERE id = ?",
                           (error, self.store.now() + self.settings["retry_backoff_s"], message["id"]))
        db.execute("COMMIT")

    def _finish_job(self, job_id):
        self.store.db.execute("UPDATE jobs SET status = CASE WHEN dead > 0 THEN 'done_with_dead_letters' ELSE 'done' END, "
                              "finished_at = ? WHERE id = ? AND done + dead = total AND finished_at IS NULL",
                              (self.store.now(), job_id))

    def job(self, job_id, tenant):
        row = self.store.db.execute("SELECT * FROM jobs WHERE id = ? AND tenant = ?", (job_id, tenant)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["dead_letters"] = [dict(r) for r in self.store.db.execute(
            "SELECT id, attempts, last_error FROM messages WHERE job_id = ? AND status = 'dead'", (job_id,))]
        return out
