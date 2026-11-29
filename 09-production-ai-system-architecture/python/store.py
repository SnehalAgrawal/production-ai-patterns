"""The application database: requests, conversations, runs and their steps, approvals, jobs, the gateway's
ledger, the registry of versions, and rate-limit windows. Business records live in billing.db, not here.
"""

import json

from common import connect, window_start

SCHEMA = """
CREATE TABLE IF NOT EXISTS counters (kind TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS requests (
  request_id TEXT PRIMARY KEY, at REAL, user TEXT, customer TEXT, method TEXT, path TEXT,
  status INTEGER, code TEXT, run_id TEXT, elapsed_s REAL);
CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, customer TEXT NOT NULL, created_at REAL);
CREATE TABLE IF NOT EXISTS messages (
  conversation_id TEXT, seq INTEGER, role TEXT, text TEXT, run_id TEXT, at REAL,
  PRIMARY KEY (conversation_id, seq));
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, request_id TEXT, conversation_id TEXT, job_id TEXT, customer TEXT, workload TEXT,
  route TEXT, status TEXT NOT NULL, reason TEXT, prompts TEXT, index_version TEXT, tool_schema_version TEXT,
  deadline_s REAL, detail_mode TEXT, started_at REAL, ended_at REAL, model_calls INTEGER DEFAULT 0,
  tool_calls INTEGER DEFAULT 0, models_answered TEXT, approval_id TEXT);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT, run_id TEXT, at REAL, component TEXT, event TEXT,
  summary TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, run_id TEXT, customer TEXT, charge_id TEXT, amount_cents INTEGER, fingerprint TEXT,
  status TEXT NOT NULL, decided_by TEXT, decided_at REAL, job_id TEXT, created_at REAL, result TEXT);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, kind TEXT, payload TEXT, submit_key TEXT UNIQUE, status TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL, lease_owner TEXT, lease_until REAL,
  available_at REAL, last_error TEXT, result TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS job_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, at REAL, event TEXT, worker TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, request_id TEXT, run_id TEXT, workload TEXT, role TEXT,
  provider TEXT, model TEXT, prompt_version TEXT, attempt INTEGER, status TEXT, input_tokens INTEGER,
  output_tokens INTEGER, tokens_estimated INTEGER, duration_s REAL);
CREATE TABLE IF NOT EXISTS registry (kind TEXT, version TEXT, digest TEXT, PRIMARY KEY (kind, version));
CREATE TABLE IF NOT EXISTS registry_active (kind TEXT PRIMARY KEY, version TEXT);
CREATE TABLE IF NOT EXISTS rate_windows (key TEXT, window_start REAL, count INTEGER, PRIMARY KEY (key, window_start));
"""

# One open approval per charge (PROTOCOL-ADDENDUM.md). A business rule, separate from billing's idempotency
# key, which only makes a retry of one approved refund recognizable.
OPEN_APPROVAL_STATUSES = ("pending", "approved", "execution_failed")
ONE_OPEN_APPROVAL = ("CREATE UNIQUE INDEX IF NOT EXISTS one_open_approval_per_charge ON approvals(charge_id) "
                     "WHERE status IN ('pending', 'approved', 'execution_failed')")

RUN_FINAL = {"answered", "pending_approval", "held_for_review", "handed_over", "failed"}
RUN_TRANSITIONS = {"running": RUN_FINAL}


class InvalidTransition(Exception):
    pass


class Store:
    def __init__(self, env):
        self.env = env
        self.db = connect(env.app_db)
        self.db.executescript(SCHEMA)
        columns = {r["name"] for r in self.db.execute("PRAGMA table_info(ledger)")}
        if "answered_by" not in columns:
            self.db.execute("ALTER TABLE ledger ADD COLUMN answered_by TEXT")
        self.db.execute(ONE_OPEN_APPROVAL)

    # ids ------------------------------------------------------------------------------------------
    def next_id(self, kind, prefix):
        self.db.execute("BEGIN IMMEDIATE")
        row = self.db.execute("SELECT n FROM counters WHERE kind = ?", (kind,)).fetchone()
        n = (row["n"] if row else 0) + 1
        self.db.execute("INSERT OR REPLACE INTO counters (kind, n) VALUES (?, ?)", (kind, n))
        self.db.execute("COMMIT")
        return f"{prefix}-{n:04d}"

    # runs -----------------------------------------------------------------------------------------
    def create_run(self, run_id, **fields):
        fields = {"id": run_id, "status": "running", **fields}
        for key in ("prompts",):
            if key in fields and not isinstance(fields[key], str):
                fields[key] = json.dumps(fields[key], sort_keys=True)
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        self.db.execute(f"INSERT INTO runs ({cols}) VALUES ({marks})", tuple(fields.values()))

    def finish_run(self, run_id, status, reason=None, **fields):
        """The run state machine: a run leaves `running` once, for one of the five final statuses."""
        row = self.db.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None or status not in RUN_TRANSITIONS.get(row["status"], set()):
            raise InvalidTransition(f"{run_id}: {row['status'] if row else None} -> {status}")
        fields = {"status": status, "reason": reason, "ended_at": self.env.clock.now(), **fields}
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE runs SET {sets} WHERE id = ?", (*fields.values(), run_id))

    def bump_run(self, run_id, column):
        self.db.execute(f"UPDATE runs SET {column} = {column} + 1 WHERE id = ?", (run_id,))

    def run(self, run_id):
        row = self.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    # registry -------------------------------------------------------------------------------------
    def register(self, kind, version, digest):
        self.db.execute("INSERT OR IGNORE INTO registry (kind, version, digest) VALUES (?, ?, ?)",
                        (kind, version, digest))

    def active(self, kind, default=None):
        row = self.db.execute("SELECT version FROM registry_active WHERE kind = ?", (kind,)).fetchone()
        if row:
            return row["version"]
        if default is not None:
            self.set_active(kind, default)
        return default

    def set_active(self, kind, version):
        self.db.execute("INSERT OR REPLACE INTO registry_active (kind, version) VALUES (?, ?)", (kind, version))

    # rate windows (edge per-user limit, gateway quota per workload) -------------------------------
    def window_count(self, key, window_s):
        start = window_start(self.env.clock.now(), window_s)
        row = self.db.execute("SELECT count FROM rate_windows WHERE key = ? AND window_start = ?",
                              (key, start)).fetchone()
        return (row["count"] if row else 0), start + window_s

    def window_hit(self, key, window_s):
        start = window_start(self.env.clock.now(), window_s)
        self.db.execute("INSERT INTO rate_windows (key, window_start, count) VALUES (?, ?, 1) "
                        "ON CONFLICT(key, window_start) DO UPDATE SET count = count + 1", (key, start))
        return self.window_count(key, window_s)
