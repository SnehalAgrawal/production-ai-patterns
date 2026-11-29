"""The API edge: who is asking, whether they may, and whether the input is acceptable, before anything
expensive happens. It owns the request id, status codes, fixed messages, and one record per request.

    python edge.py serve <scenario dir> [--port 8043]    a local HTTP server (real clock), for trying it

Endpoints:
    POST /chat                    customer   {"message": str, "conversation_id": str?}
    POST /jobs                    operator   {"tickets": [{"customer", "question"}], "submit_key": str}
    GET  /jobs/<id>               operator
    POST /jobs/<id>/requeue       operator
    POST /approvals/<id>          reviewer   {"decision": "approve" | "reject", "fingerprint": str}
    GET  /approvals/<id>          reviewer
    GET  /runs/<id>               operator
    GET  /health                  anyone
"""

import argparse
import hashlib
import hmac
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common import Env, load_json
from guardrails import check_message
from observe import error_type, steps
from service import Conflict, NotFound, Service

STATUS_HTTP = {"answered": 200, "pending_approval": 200, "held_for_review": 200, "handed_over": 200}
FAILED_HTTP = {"model_unavailable": 503, "rate_limited": 503, "deadline_exceeded": 504, "quota_deferred": 503,
               "internal_error": 500}
# (method, pattern, handler, role, template): logs name the template, never the raw path.
ROUTES = [
    ("POST", re.compile(r"^/chat$"), "chat", "customer", "/chat"),
    ("POST", re.compile(r"^/jobs$"), "submit_jobs", "operator", "/jobs"),
    ("GET", re.compile(r"^/jobs/(job-\d+)$"), "get_job", "operator", "/jobs/{id}"),
    ("POST", re.compile(r"^/jobs/(job-\d+)/requeue$"), "requeue_job", "operator", "/jobs/{id}/requeue"),
    ("POST", re.compile(r"^/approvals/(apr-\d+)$"), "decide", "reviewer", "/approvals/{id}"),
    ("GET", re.compile(r"^/approvals/(apr-\d+)$"), "get_approval", "reviewer", "/approvals/{id}"),
    ("GET", re.compile(r"^/runs/(run-\d+)$"), "get_run", "operator", "/runs/{id}"),
]


class Reject(Exception):
    def __init__(self, status, code, headers=None):
        super().__init__(code)
        self.status, self.code, self.headers = status, code, headers or {}


class App:
    def __init__(self, env, service=None):
        self.env = env
        self.service = service or Service(env)
        self.store = self.service.store
        self.users = load_json("accounts.json")["users"]
        self.customers = {u["customer"] for u in self.users if u["customer"]}
        self.cfg = env.settings["edge"]

    def authenticate(self, headers):
        auth = headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            raise Reject(401, "unauthorized")
        digest = hashlib.sha256(auth[len("Bearer "):].encode()).hexdigest()
        for u in self.users:
            if hmac.compare_digest(digest, u["token_sha256"]):
                return u
        raise Reject(401, "unauthorized")

    def handle(self, method, path, headers, body):
        """One request. Returns (status, headers, body dict).

        With the store working, an unexpected error returns 500 internal_error and writes the request record.
        If recording itself fails (a persistence failure), the response is still returned where possible, but
        no durable record is guaranteed (PROTOCOL-ADDENDUM.md).
        """
        try:
            headers = {k.lower(): v for k, v in headers.items()}
        except Exception:
            headers = {}
        request_id, started = None, None
        user, run_id, endpoint, exc_type = None, None, "unmatched", None
        hdrs = {}
        try:
            request_id = self.store.next_id("request", "req")
            started = self.env.clock.now()
            if method == "GET" and path == "/health":
                endpoint = "/health"
                status, out = 200, {"ok": True}
            else:
                match = next(((name, role, tpl, m) for (meth, rx, name, role, tpl) in ROUTES
                              if meth == method and (m := rx.match(path))), None)
                if match is None:
                    raise Reject(404, "not_found")
                name, role, endpoint, m = match
                user = self.authenticate(headers)
                if user["role"] != role:
                    raise Reject(403, "forbidden")
                limit = self.cfg["user_limit"]
                count, window_end = self.store.window_hit(f"user:{user['user']}", limit["window_s"])
                if count > limit["requests"]:
                    retry = max(1, int(round(window_end - self.env.clock.now())))
                    raise Reject(429, "rate_limited", {"Retry-After": str(retry)})
                if len(body) > self.cfg["max_body_bytes"]:
                    raise Reject(413, "body_too_large")
                data = {}
                if method == "POST":
                    try:
                        data = json.loads(body.decode("utf-8") or "{}")
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        raise Reject(400, "invalid_json") from None
                    if not isinstance(data, dict):
                        raise Reject(400, "invalid_json")
                status, out = getattr(self, name)(user, request_id, data, *m.groups())
                run_id = out.get("run_id")
        except Reject as r:
            status, out, hdrs = r.status, {"error": r.code}, r.headers
        except NotFound as e:
            status, out = 404, {"error": str(e)}
        except Conflict as e:
            status, out = 409, {"error": e.code}
        except Exception as e:  # the edge owns the response: a generic 500, never the exception's message
            status, out, exc_type = 500, {"error": "internal_error"}, error_type(e)
        now = self._now()
        elapsed = round(now - started, 6) if (started is not None and now is not None) else None
        out = {**out, "request_id": request_id, "elapsed_s": elapsed}
        code = out.get("error") or out.get("status")
        # Each recording step is attempted on its own; a failure to record never replaces the response.
        try:
            self.store.db.execute(
                "INSERT INTO requests (request_id, at, user, customer, method, path, status, code, run_id, elapsed_s) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (request_id, started, user and user["user"], user and user["customer"], method, endpoint, status,
                 code, run_id, elapsed))
        except Exception as e:
            self._safe_log("record_failed", request_id=request_id, code="internal_error", error_type=error_type(e))
        self._safe_log("response", request_id=request_id, run_id=run_id, method=method if method in ("GET", "POST") else None,
                       endpoint=endpoint, http_status=status, code=code, elapsed_s=elapsed, error_type=exc_type)
        if run_id:
            try:
                self.service.trace(request_id, run_id).step("edge", "response", {"status": status},
                                                            log={"http_status": status})
            except Exception as e:
                self._safe_log("record_failed", request_id=request_id, code="internal_error", error_type=error_type(e))
        return status, {"X-Request-Id": request_id or "none", **hdrs}, out

    def _now(self):
        try:
            return self.env.clock.now()
        except Exception:
            return None

    def _safe_log(self, event, **fields):
        try:
            self.service.logger.log("edge", event, **fields)
        except Exception:
            pass  # if the log can't be written either, nothing is recorded (PROTOCOL-ADDENDUM.md)

    # endpoints ---------------------------------------------------------------------------------------
    def chat(self, user, request_id, data):
        code = check_message(data.get("message"), self.cfg["max_message_chars"])
        if code:
            raise Reject(400, code)
        cid = data.get("conversation_id")
        if cid is not None and not isinstance(cid, str):
            raise Reject(400, "invalid_conversation_id")
        trace = self.service.trace(request_id)
        trace.step("edge", "request_accepted", {"user": user["user"], "customer": user["customer"]},
                   log={"user": user["user"], "customer": user["customer"], "endpoint": "/chat"})
        out = self.service.chat(user["customer"], cid, data["message"], trace)
        if out["status"] == "failed":
            return FAILED_HTTP[out["reason"]], {"error": out["reason"], "run_id": out["run_id"], "status": "failed"}
        return STATUS_HTTP[out["status"]], {k: out[k] for k in ("conversation_id", "run_id", "status", "reply", "approval_id",
                                                                "approval_status")}

    def submit_jobs(self, user, request_id, data):
        tickets, key = data.get("tickets"), data.get("submit_key")
        if not isinstance(tickets, list) or not tickets or not isinstance(key, str) or not key:
            raise Reject(400, "invalid_batch")
        for t in tickets:
            if not isinstance(t, dict) or t.get("customer") not in self.customers \
                    or check_message(t.get("question"), self.cfg["max_message_chars"]):
                raise Reject(400, "invalid_ticket")
        ids, duplicate = self.service.submit_batch(tickets, key)
        return 202, {"job_ids": ids, "duplicate": duplicate}

    def get_job(self, user, request_id, data, job_id):
        job = self.service.jobs.get(job_id)
        if job is None:
            raise NotFound("job_not_found")
        return 200, {k: job[k] for k in ("id", "kind", "status", "attempts", "max_attempts", "last_error", "result")}

    def requeue_job(self, user, request_id, data, job_id):
        if not self.service.jobs.requeue(job_id):
            raise Conflict("not_dead_lettered")
        return 200, {"id": job_id, "status": "queued"}

    def decide(self, user, request_id, data, approval_id):
        if data.get("decision") not in ("approve", "reject") or not isinstance(data.get("fingerprint"), str):
            raise Reject(400, "invalid_decision")
        return 200, self.service.decide(user["user"], approval_id, data["decision"], data["fingerprint"])

    def get_approval(self, user, request_id, data, approval_id):
        a = self.service.approval(approval_id)
        if a is None:
            raise NotFound("approval_not_found")
        return 200, {k: a[k] for k in ("id", "customer", "charge_id", "amount_cents", "fingerprint", "status", "job_id")}

    def get_run(self, user, request_id, data, run_id):
        run = self.store.run(run_id)
        if run is None:
            raise NotFound("run_not_found")
        return 200, {"run": run, "steps": [{k: s[k] for k in ("component", "event", "summary")}
                                           for s in steps(self.store, request_id=run["request_id"])]}


# A local HTTP server, for trying the demo by hand -------------------------------------------------

def make_server(app, port):
    lock = threading.Lock()  # one request at a time: keeps SQLite simple; a real server would use a pool

    class Handler(BaseHTTPRequestHandler):
        def _go(self, method):
            try:
                n = max(0, int(self.headers.get("Content-Length") or 0))
                body = self.rfile.read(min(n, app.cfg["max_body_bytes"] + 1)) if n else b""
                with lock:
                    status, headers, out = app.handle(method, self.path, dict(self.headers), body)
            except Exception:  # the last owner: a bare 500 if the connection is still open
                status, headers, out = 500, {}, {"error": "internal_error"}
            payload = json.dumps(out).encode()
            self.send_response(status)
            for k, v in {**headers, "Content-Type": "application/json", "Content-Length": str(len(payload))}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            self._go("GET")

        def do_POST(self):
            self._go("POST")

        def log_message(self, *args):
            pass  # the app writes its own JSON log

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["serve"])
    p.add_argument("directory")
    p.add_argument("--port", type=int, default=8043)
    a = p.parse_args()
    env = Env.create(a.directory, real_clock=True)
    server = make_server(App(env), a.port)
    print(f"listening on http://127.0.0.1:{a.port} (state in {a.directory}); Ctrl-C to stop")
    server.serve_forever()


if __name__ == "__main__":
    main()
