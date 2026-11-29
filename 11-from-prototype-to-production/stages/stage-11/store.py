"""State out of the process: one SQLite database shared by every instance of the service.

- Conversations belong to one customer; their turns are rows with a sequence number.
- Questions and replies are stored once, as content with an expiry date, and referred to by id from turns and
  traces, so retention and deletion apply in one place.
- Every request leaves a request record (written by the edge) and, for chat, a trace.
- Small shared state: per-user request counters, flags (the kill switch), and id counters.
- Approvals: a refund waiting for a person, the evidence they see, their decision, and the outcome. At most one
  open approval (pending, approved, or unknown) per charge, enforced by a partial unique index.
- The ledger: one row per model call, with its tags, tokens, price and outcome.
- Jobs and their messages: the queue of the background path (see jobs.py).
- Since stage 11, erasure: a user's stored messages are deleted (with secure_delete on, so the text doesn't linger
  in the database file), and the customer's words copied into approval evidence are replaced. The audit record (see
  audit.py) holds no message text and stays as it is.
- Releases: each requested change, its manifest, its state and the gate's result. Since stage 10, every conversation,
  trace, ledger row and approval names the release that served it.
- Admission after an outage (since stage 7, PROTOCOL-ADDENDUM-2.md): the pause the provider asked for (until its
  rate-limit window resets), and the ramp of chat turns admitted per second after the provider recovers, counted for
  every instance together. It is not a tenant's state:
  the provider's limit is the account's.

Since stage 9, every row carries its tenant, and every query that reads rows filters by the tenant it is given. A
conversation, trace, approval, job or ledger row of another tenant is simply not found.

Each instance opens its own connection. Every write is one short transaction that never waits on anything.
"""

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS ids (kind TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS content (id TEXT PRIMARY KEY, kind TEXT, text TEXT, created_at REAL, expires_at REAL);
CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, tenant TEXT, release_id TEXT, customer TEXT, user TEXT, title TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS turns (conversation_id TEXT, seq INTEGER, role TEXT, content_id TEXT,
  PRIMARY KEY (conversation_id, seq));
CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, tenant TEXT, at REAL, instance TEXT, method TEXT, endpoint TEXT,
  user TEXT, status INTEGER, elapsed REAL);
CREATE TABLE IF NOT EXISTS traces (request_id TEXT PRIMARY KEY, tenant TEXT, release_id TEXT, at REAL, conversation_id TEXT, user TEXT,
  customer TEXT, prompt_version TEXT, model TEXT, index_version TEXT, retrieved TEXT, spans TEXT,
  question_ref TEXT, reply_ref TEXT, question_sha TEXT, outcome TEXT, tokens_in INTEGER, tokens_out INTEGER);
CREATE TABLE IF NOT EXISTS limits (user TEXT, window_start REAL, count INTEGER, PRIMARY KEY (user, window_start));
CREATE TABLE IF NOT EXISTS flags (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS admission (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, tenant TEXT NOT NULL, release_id TEXT, conversation_id TEXT, customer TEXT, charge_id TEXT,
  amount_cents INTEGER, action TEXT, action_sha256 TEXT, evidence TEXT, status TEXT, created_at REAL,
  decided_at REAL, decided_by TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS ledger (seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT, release_id TEXT, request_id TEXT, at REAL, feature TEXT,
  step TEXT, prompt_version TEXT, workload TEXT, model TEXT, outcome TEXT, tokens_in INTEGER, tokens_out INTEGER,
  cost_nano_usd INTEGER, price_version TEXT);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, tenant TEXT, kind TEXT, status TEXT, total INTEGER, done INTEGER,
  dead INTEGER, created_at REAL, finished_at REAL, submitted_by TEXT);
CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, tenant TEXT, job_id TEXT, payload TEXT, status TEXT, attempts INTEGER,
  lease_token TEXT, lease_until REAL, available_at REAL, created_at REAL, done_at REAL, last_error TEXT);
CREATE TABLE IF NOT EXISTS releases (id TEXT PRIMARY KEY, change TEXT, state TEXT, gate TEXT, requested_by TEXT,
  created_at REAL, finished_at REAL, manifest TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_approval_per_charge ON approvals (tenant, charge_id)
  WHERE status IN ('pending', 'approved', 'unknown');
"""

OPEN = ("pending", "approved", "unknown")

DAY = 86400.0


class Store:
    def __init__(self, world, path, settings):
        self.world = world
        self.settings = settings
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=0)
        self.db.row_factory = sqlite3.Row
        world.rt.watch(self.db)
        self.db.execute("PRAGMA secure_delete = ON")  # since stage 11: deleted content is overwritten in the file
        self.db.executescript(SCHEMA)

    def now(self):
        return self.world.rt.now()

    def tx(self, statements):
        """Run (sql, params) pairs in one transaction."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            out = [self.db.execute(sql, params) for sql, params in statements]
            self.db.execute("COMMIT")
            return out
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def next_id(self, kind):
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("INSERT INTO ids (kind, n) VALUES (?, 1) ON CONFLICT(kind) DO UPDATE SET n = n + 1", (kind,))
        n = self.db.execute("SELECT n FROM ids WHERE kind = ?", (kind,)).fetchone()[0]
        self.db.execute("COMMIT")
        return f"{kind}-{n:04d}"

    # -- content -------------------------------------------------------------------------------------------------------
    def put_content(self, kind, text):
        content_id = self.next_id("content")
        expires = self.now() + self.settings["content_retention_days"] * DAY
        self.tx([("INSERT INTO content VALUES (?, ?, ?, ?, ?)", (content_id, kind, text, self.now(), expires))])
        return content_id

    def content(self, content_id):
        row = self.db.execute("SELECT text, expires_at FROM content WHERE id = ?", (content_id,)).fetchone()
        return row["text"] if row and row["expires_at"] > self.now() else None

    # -- conversations -------------------------------------------------------------------------------------------------
    def create_conversation(self, tenant, customer, user):
        conversation_id = self.next_id("conv")
        self.tx([("INSERT INTO conversations VALUES (?, ?, NULL, ?, ?, NULL, ?)",
                  (conversation_id, tenant, customer, user, self.now()))])
        return conversation_id

    def conversation(self, conversation_id, tenant, customer):
        row = self.db.execute("SELECT * FROM conversations WHERE id = ? AND tenant = ? AND customer = ?",
                              (conversation_id, tenant, customer)).fetchone()
        return dict(row) if row else None

    def history(self, conversation_id, limit):
        rows = self.db.execute("SELECT role, content_id FROM turns WHERE conversation_id = ? ORDER BY seq DESC LIMIT ?",
                               (conversation_id, limit)).fetchall()
        turns = [{"role": r["role"], "content": self.content(r["content_id"]) or ""} for r in reversed(rows)]
        return [t for t in turns if t["content"]]

    def add_turns(self, conversation_id, turns):
        refs = [(role, self.put_content(role, text)) for role, text in turns]
        self.db.execute("BEGIN IMMEDIATE")
        seq = self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM turns WHERE conversation_id = ?",
                              (conversation_id,)).fetchone()[0]
        for role, ref in refs:
            seq += 1
            self.db.execute("INSERT INTO turns VALUES (?, ?, ?, ?)", (conversation_id, seq, role, ref))
        self.db.execute("COMMIT")
        return [ref for _, ref in refs]

    def set_title(self, conversation_id, title):
        self.tx([("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))])

    # -- records -------------------------------------------------------------------------------------------------------
    def write_request(self, row):
        self.tx([("INSERT INTO requests VALUES (:id, :tenant, :at, :instance, :method, :endpoint, :user, :status, "
                  ":elapsed)", row)])

    def write_trace(self, row):
        row = dict(row, retrieved=json.dumps(row["retrieved"]), spans=json.dumps(row["spans"]))
        columns = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        self.tx([(f"INSERT INTO traces ({columns}) VALUES ({marks})", row)])

    def trace(self, request_id, tenant):
        row = self.db.execute("SELECT * FROM traces WHERE request_id = ? AND tenant = ?", (request_id, tenant)).fetchone()
        if not row:
            return None
        out = dict(row)
        out["retrieved"] = json.loads(out["retrieved"])
        out["spans"] = json.loads(out["spans"])
        return out

    # -- shared counters and flags ---------------------------------------------------------------------------------------
    def count_request(self, user, window_s):
        window = (int(self.now()) // window_s) * window_s
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("INSERT INTO limits VALUES (?, ?, 1) ON CONFLICT(user, window_start) DO UPDATE SET count = count + 1",
                        (user, window))
        count = self.db.execute("SELECT count FROM limits WHERE user = ? AND window_start = ?", (user, window)).fetchone()[0]
        self.db.execute("COMMIT")
        return count, window + window_s

    def flag(self, name):
        row = self.db.execute("SELECT value FROM flags WHERE name = ?", (name,)).fetchone()
        return row["value"] if row else None

    def set_flag(self, name, value):
        self.tx([("INSERT INTO flags VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                  (name, value))])

    # -- admission after an outage ---------------------------------------------------------------------------------------
    def _admission(self, name):
        row = self.db.execute("SELECT value FROM admission WHERE name = ?", (name,)).fetchone()
        return json.loads(row["value"]) if row else None

    def _set_admission(self, name, value):
        if value is None:
            self.db.execute("DELETE FROM admission WHERE name = ?", (name,))
        else:
            self.db.execute("INSERT INTO admission VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                            (name, json.dumps(value, sort_keys=True)))

    def pause_left(self, tenant=None):
        """Seconds until the provider's rate-limit window resets, if a call was refused for it, or (with `tenant`)
        until that tenant's interactive share reopens, whichever is later; else 0."""
        untils = [self._admission("pause_until"), self._admission(f"pause_until:{tenant}") if tenant else None]
        return max([0.0] + [u - self.now() for u in untils if u is not None])

    def tenant_paused(self, tenant, until):
        """Since stage 9: a tenant's interactive share ran out; its chat turns wait until the share reopens. Only
        that tenant's: the others' shares are their own."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self._set_admission(f"pause_until:{tenant}", max(until, self._admission(f"pause_until:{tenant}") or 0.0))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def rate_limited(self, until, ramp):
        """The provider refused a call until `until`: pause every instance until then, and halve the ramp (or start
        one at the end of the pause)."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self._set_admission("pause_until", max(until, self._admission("pause_until") or 0.0))
            state = self._admission("ramp")
            second = int(self.now())
            if state is None:
                state = {"from": until, "rate": ramp["start"], "rate_at": int(until), "second": None, "admitted": 0}
            else:
                # halve now; grow again only once the pause is over
                state.update(rate=max(1, self._ramp_rate(state, second, ramp) // 2), rate_at=max(second, int(until)))
            self._set_admission("ramp", state)
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def recovered(self, ramp):
        """A breaker closed after being open: start the ramp now, unless one is already running."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if self._admission("ramp") is None:
                now = self.now()
                self._set_admission("ramp", {"from": now, "rate": ramp["start"], "rate_at": int(now), "second": None,
                                             "admitted": 0})
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    @staticmethod
    def _ramp_rate(state, second, ramp):
        return state["rate"] + ramp["step"] * max(0, second - state["rate_at"])

    def admit_turn(self, ramp, tenant=None):
        """Admit one chat turn to the model path, or not: (admitted, seconds until the pause ends)."""
        now = self.now()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            left = self.pause_left(tenant)
            if left > 0:
                self.db.execute("COMMIT")
                return False, left
            state = self._admission("ramp")
            if state is None or now < state["from"]:
                self.db.execute("COMMIT")
                return True, 0.0
            second = int(now)
            rate = self._ramp_rate(state, second, ramp)
            if rate >= ramp["end"]:
                self._set_admission("ramp", None)
                self.db.execute("COMMIT")
                return True, 0.0
            if state["second"] != second:
                state.update(second=second, admitted=0)
            admitted = state["admitted"] < rate
            if admitted:
                state["admitted"] += 1
            self._set_admission("ramp", state)
            self.db.execute("COMMIT")
            return admitted, 0.0
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    # -- approvals -------------------------------------------------------------------------------------------------------
    def open_approval(self, tenant, charge_id):
        marks = ", ".join("?" for _ in OPEN)
        row = self.db.execute(f"SELECT * FROM approvals WHERE tenant = ? AND charge_id = ? AND status IN ({marks})",
                              (tenant, charge_id, *OPEN)).fetchone()
        return self._approval(row)

    def create_approval(self, row):
        approval_id = self.next_id("apr")
        row = dict(row, id=approval_id, status="pending", created_at=self.now(), decided_at=None, decided_by=None,
                   result=None, action=json.dumps(row["action"], sort_keys=True), evidence=json.dumps(row["evidence"]))
        columns = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        self.tx([(f"INSERT INTO approvals ({columns}) VALUES ({marks})", row)])
        return approval_id

    def approval(self, approval_id, tenant):
        return self._approval(self.db.execute("SELECT * FROM approvals WHERE id = ? AND tenant = ?",
                                              (approval_id, tenant)).fetchone())

    def approvals(self, status, tenant):
        rows = self.db.execute("SELECT * FROM approvals WHERE status = ? AND tenant = ? ORDER BY created_at",
                               (status, tenant)).fetchall()
        return [self._approval(r) for r in rows]

    def set_approval(self, approval_id, expected, **fields):
        """Change an approval only if its status is still one of `expected`. Returns True if it changed."""
        if "result" in fields:
            fields["result"] = json.dumps(fields["result"], sort_keys=True)
        sets = ", ".join(f"{k} = ?" for k in fields)
        marks = ", ".join("?" for _ in expected)
        cursor = self.tx([(f"UPDATE approvals SET {sets} WHERE id = ? AND status IN ({marks})",
                           (*fields.values(), approval_id, *expected))])[0]
        return cursor.rowcount == 1

    @staticmethod
    def _approval(row):
        if row is None:
            return None
        out = dict(row)
        for key in ("action", "evidence", "result"):
            out[key] = json.loads(out[key]) if out[key] else None
        return out

    # -- ledger ----------------------------------------------------------------------------------------------------------
    def write_ledger(self, row):
        row = {k: row.get(k) for k in ("tenant", "release_id", "request_id", "at", "feature", "step", "prompt_version", "workload",
                                       "model", "outcome", "tokens_in", "tokens_out", "cost_nano_usd", "price_version")}
        self.tx([("INSERT INTO ledger (tenant, release_id, request_id, at, feature, step, prompt_version, workload, "
                  "model, outcome, tokens_in, tokens_out, cost_nano_usd, price_version) VALUES (:tenant, :release_id, "
                  ":request_id, :at, "
                  ":feature, :step, :prompt_version, :workload, :model, :outcome, :tokens_in, :tokens_out, "
                  ":cost_nano_usd, :price_version)", row)])

    def costs(self, tenant):
        groups = [dict(r) for r in self.db.execute(
            "SELECT feature, prompt_version, COUNT(*) AS calls, SUM(cost_nano_usd) AS cost_nano_usd FROM ledger "
            "WHERE tenant = ? GROUP BY feature, prompt_version ORDER BY feature, prompt_version", (tenant,))]
        per_task = {}
        for feature, cost, successes in self.db.execute(
                "SELECT l.feature, SUM(l.cost_nano_usd), (SELECT COUNT(*) FROM traces t WHERE t.outcome = 'answered' "
                "AND t.tenant = l.tenant AND t.request_id IN (SELECT request_id FROM ledger WHERE feature = l.feature)) "
                "FROM ledger l WHERE l.tenant = ? GROUP BY l.feature", (tenant,)):
            per_task[feature] = round(cost / successes) if successes else None
        return {"groups": groups, "cost_per_successful_task_nano_usd": per_task,
                "total_nano_usd": sum(g["cost_nano_usd"] for g in groups)}

    # -- releases --------------------------------------------------------------------------------------------------------
    def create_release(self, change, requested_by, manifest, state="evaluating"):
        release_id = self.next_id("rel")
        self.tx([("INSERT INTO releases VALUES (?, ?, ?, NULL, ?, ?, NULL, ?)",
                  (release_id, json.dumps(change, sort_keys=True), state, requested_by, self.now(),
                   json.dumps(manifest, sort_keys=True)))])
        return release_id

    def finish_release(self, release_id, state, gate):
        self.tx([("UPDATE releases SET state = ?, gate = ?, finished_at = ? WHERE id = ?",
                  (state, json.dumps(gate, sort_keys=True), self.now(), release_id))])

    def set_release_state(self, release_id, state):
        self.tx([("UPDATE releases SET state = ? WHERE id = ?", (state, release_id))])

    def set_conversation_release(self, conversation_id, release_id):
        self.tx([("UPDATE conversations SET release_id = ? WHERE id = ?", (release_id, conversation_id))])

    def release(self, release_id):
        row = self.db.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["change"] = json.loads(out["change"])
        out["gate"] = json.loads(out["gate"]) if out["gate"] else None
        out["manifest"] = json.loads(out["manifest"]) if out["manifest"] else None
        return out

    # -- erasure ---------------------------------------------------------------------------------------------------------
    def erase_user_content(self, tenant, user):
        conversations = [r[0] for r in self.db.execute("SELECT id FROM conversations WHERE tenant = ? AND user = ?",
                                                       (tenant, user))]
        marks = ", ".join("?" for _ in conversations) or "NULL"
        refs = [r[0] for r in self.db.execute(f"SELECT content_id FROM turns WHERE conversation_id IN ({marks})",
                                              conversations)]
        approvals = self.db.execute(f"SELECT id, evidence FROM approvals WHERE tenant = ? AND conversation_id IN "
                                    f"({marks})", (tenant, *conversations)).fetchall()
        statements = [(f"DELETE FROM content WHERE id IN ({', '.join('?' for _ in refs) or 'NULL'})", refs)]
        for approval_id, evidence in approvals:
            redacted = dict(json.loads(evidence), customer_words="[erased]")
            statements.append(("UPDATE approvals SET evidence = ? WHERE id = ?", (json.dumps(redacted), approval_id)))
        self.tx(statements)
        return {"conversations": len(conversations), "messages_deleted": len(refs), "approvals_redacted": len(approvals)}
