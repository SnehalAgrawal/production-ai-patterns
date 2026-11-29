"""State out of the process: one SQLite database shared by every instance of the service.

- Conversations belong to one customer; their turns are rows with a sequence number.
- Questions and replies are stored once, as content with an expiry date, and referred to by id from turns and
  traces, so retention and deletion apply in one place.
- Every request leaves a request record (written by the edge) and, for chat, a trace.
- Small shared state: per-user request counters, flags (the kill switch), and id counters.

Each instance opens its own connection. Every write is one short transaction that never waits on anything.
"""

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS ids (kind TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS content (id TEXT PRIMARY KEY, kind TEXT, text TEXT, created_at REAL, expires_at REAL);
CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, customer TEXT, user TEXT, title TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS turns (conversation_id TEXT, seq INTEGER, role TEXT, content_id TEXT,
  PRIMARY KEY (conversation_id, seq));
CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, at REAL, instance TEXT, method TEXT, endpoint TEXT,
  user TEXT, status INTEGER, elapsed REAL);
CREATE TABLE IF NOT EXISTS traces (request_id TEXT PRIMARY KEY, at REAL, conversation_id TEXT, user TEXT,
  customer TEXT, prompt_version TEXT, model TEXT, index_version TEXT, retrieved TEXT, spans TEXT,
  question_ref TEXT, reply_ref TEXT, question_sha TEXT, outcome TEXT, tokens_in INTEGER, tokens_out INTEGER);
CREATE TABLE IF NOT EXISTS limits (user TEXT, window_start REAL, count INTEGER, PRIMARY KEY (user, window_start));
CREATE TABLE IF NOT EXISTS flags (name TEXT PRIMARY KEY, value TEXT);
"""

DAY = 86400.0


class Store:
    def __init__(self, world, path, settings):
        self.world = world
        self.settings = settings
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=0)
        self.db.row_factory = sqlite3.Row
        world.rt.watch(self.db)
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
    def create_conversation(self, customer, user):
        conversation_id = self.next_id("conv")
        self.tx([("INSERT INTO conversations VALUES (?, ?, ?, NULL, ?)", (conversation_id, customer, user, self.now()))])
        return conversation_id

    def conversation(self, conversation_id, customer):
        row = self.db.execute("SELECT * FROM conversations WHERE id = ? AND customer = ?",
                              (conversation_id, customer)).fetchone()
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
        self.tx([("INSERT INTO requests VALUES (:id, :at, :instance, :method, :endpoint, :user, :status, :elapsed)",
                  row)])

    def write_trace(self, row):
        row = dict(row, retrieved=json.dumps(row["retrieved"]), spans=json.dumps(row["spans"]))
        columns = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        self.tx([(f"INSERT INTO traces ({columns}) VALUES ({marks})", row)])

    def trace(self, request_id):
        row = self.db.execute("SELECT * FROM traces WHERE request_id = ?", (request_id,)).fetchone()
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
