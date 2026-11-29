"""Unit tests: one component at a time, deterministic, no model. About a second.

    python -m unittest
"""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import guardrails as g
from billing import Billing, KeyReused
from common import Deadline, DeadlineExceeded, Env, load_json
from edge import App, make_server
from gateway import Gateway, ModelUnavailable, QuotaDeferred
from jobs import Jobs, LeaseLost
from observe import Logger, Trace
from retrieval import build, document_paths
from store import InvalidTransition, Store
from tools import Tools

FX = load_json("fixtures.json")
TOK = FX["demo_tokens"]
Q = FX["questions"]


def env(**overrides):
    return Env.create(tempfile.mkdtemp(), overrides)


def trace(e, store):
    return Trace(e, store, Logger(e), "req-test", "run-test")


class Guardrails(unittest.TestCase):
    def test_message_checks(self):
        self.assertEqual(g.check_message("", 10), "empty_message")
        self.assertEqual(g.check_message("  \n", 10), "empty_message")
        self.assertEqual(g.check_message("x" * 11, 10), "message_too_long")
        self.assertEqual(g.check_message(5, 10), "invalid_message")
        self.assertIsNone(g.check_message("hello", 10))

    def test_schema(self):
        self.assertEqual(g.parse('{"answer": "cut', "drafter")[1], ["not valid JSON"])
        obj, problems = g.parse('{"action": "tool", "tool": "offer_refund", "args": {}}', "drafter")
        self.assertIsNone(obj)
        self.assertIn("tool request on a route with no tools", problems)
        self.assertIsNotNone(g.parse('{"route": "help_center"}', "router")[0])
        self.assertIsNone(g.parse('{"route": "sales"}', "router")[0])
        self.assertIsNotNone(g.parse('{"action": "final", "answer": "ok", "refund_offer": null}', "agent")[0])

    def test_values_against_tools(self):
        results = [[{"charge_id": "CH-5501", "invoice": "INV-1043", "amount": "$20.00", "amount_cents": 2000}]]
        self.assertEqual(g.values_against_tools("You paid $20.00 for INV-1043 (CH-5501).", results), [])
        self.assertEqual(len(g.values_against_tools("You paid $25.00 for INV-1043.", results)), 1)
        self.assertEqual(len(g.values_against_tools("See CH-9999.", results)), 1)

    def test_numbers_and_claims(self):
        self.assertEqual(g.numbers_against_sections("after 1 day and 3 days", ["1 day, 3 days, 7 days"]), [])
        self.assertEqual(len(g.numbers_against_sections("costs $300", ["$100 | $250"])), 1)
        self.assertTrue(g.action_claims("We have issued a refund of $25.00.", []))
        self.assertTrue(g.action_claims("Your charge was refunded.", []))
        self.assertFalse(g.action_claims("I've asked our team to refund CH-5502.", []))


class Billing_(unittest.TestCase):
    def test_key_replays_and_refuses_reuse(self):
        b = Billing(env())
        first = b.refund("CH-5502", 2000, "k1")
        self.assertEqual(b.refund("CH-5502", 2000, "k1"), {"refund_id": first["refund_id"], "replayed": True})
        with self.assertRaises(KeyReused):
            b.refund("CH-5501", 2000, "k1")
        self.assertEqual(len(b.refund_rows()), 1)

    def test_no_key_repeats(self):
        b = Billing(env())
        b.refund("CH-5502", 2000)
        b.refund("CH-5502", 2000)
        self.assertEqual(len(b.refund_rows("CH-5502")), 2)


class Tools_(unittest.TestCase):
    def setUp(self):
        self.env = env()
        self.store = Store(self.env)
        self.tools = Tools(self.env, self.store)
        self.trace = trace(self.env, self.store)

    def call(self, route, name, args, customer="org-acme"):
        return self.tools.call(customer, route, name, args, self.trace)

    def test_identity_from_session(self):
        self.assertEqual(self.call("billing_investigation", "get_payments", {"month": "2026-10", "customer": "org-other"})["error"],
                         "argument_provenance")
        rows = self.call("billing_investigation", "get_payments", {"month": "2026-10"})["result"]
        self.assertEqual([r["charge_id"] for r in rows], ["CH-5501", "CH-5502"])

    def test_ownership_and_route(self):
        self.assertEqual(self.call("billing_investigation", "get_refund_status", {"charge_id": "CH-5401"})["error"], "not_owned")
        self.assertEqual(self.call("billing_investigation", "get_refund_status", {"charge_id": "CH-0000"})["error"], "not_owned")
        self.assertEqual(self.call("help_center", "get_payments", {"month": "2026-10"})["error"], "tool_not_allowed")
        self.assertEqual(self.tools.offer_refund("org-acme", "run-test", "CH-5401", self.trace)["error"], "not_owned")


class Gateway_(unittest.TestCase):
    class Fake:
        name = "fake"

        def __init__(self, outcomes):
            self.outcomes = list(outcomes)
            self.calls = []

        def complete(self, model, role, messages, timeout_s):
            self.calls.append((model, timeout_s))
            out = self.outcomes.pop(0)
            if isinstance(out, Exception):
                raise out
            return {"text": out, "model": model, "input_tokens": 1, "output_tokens": 1, "tokens_estimated": True}

    def gateway(self, outcomes, **overrides):
        self.env = env(**overrides)
        self.store = Store(self.env)
        self.fake = self.Fake(outcomes)
        return Gateway(self.env, self.store, provider=self.fake)

    def call(self, gw, role="drafter", workload="chat", seconds=10):
        return gw.call(role, [], trace=trace(self.env, self.store), workload=workload,
                       deadline=Deadline(self.env.clock, seconds), prompt_version="v1")

    def test_retry_then_fallback(self):
        from providers import Unavailable
        gw = self.gateway([Unavailable("x")] * 3 + ["ok"])
        self.assertEqual(self.call(gw)["model"], "drafter-backup")
        self.assertEqual([m for m, _ in self.fake.calls], ["drafter-medium"] * 3 + ["drafter-backup"])

    def test_all_unavailable(self):
        from providers import Unavailable
        gw = self.gateway([Unavailable("x")] * 6)
        with self.assertRaises(ModelUnavailable):
            self.call(gw)

    def test_deadline_is_propagated(self):
        gw = self.gateway(["ok"])
        self.env.clock.advance(0)
        self.call(gw, seconds=3)
        self.assertEqual(self.fake.calls[0][1], 3)  # the call got what was left, not the 8 s cap
        with self.assertRaises(DeadlineExceeded):
            self.call(gw, seconds=0)

    def test_quota_defers_without_a_provider_call(self):
        gw = self.gateway(["ok"] * 7)
        for _ in range(6):
            self.call(gw, role="router", workload="batch")
        with self.assertRaises(QuotaDeferred):
            self.call(gw, role="router", workload="batch")
        self.assertEqual(len(self.fake.calls), 6)
        self.call(gw, role="router", workload="chat")  # chat has no quota of its own
        self.assertEqual(len(self.fake.calls), 7)


class Jobs_(unittest.TestCase):
    def setUp(self):
        self.env = env()
        self.store = Store(self.env)
        self.jobs = Jobs(self.env, self.store)

    def test_submit_key_dedupes(self):
        a = self.jobs.submit("k", {}, "key-1")
        b = self.jobs.submit("k", {}, "key-1")
        self.assertEqual((a[0], a[1], b[0], b[1]), ("job-0001", True, "job-0001", False))

    def test_lease_expiry_and_fencing(self):
        job_id, _ = self.jobs.submit("k", {}, "key-1")
        self.assertEqual(self.jobs.lease("a")["id"], job_id)
        self.assertIsNone(self.jobs.lease("b"))  # still leased
        self.env.clock.advance(31)
        self.assertEqual(self.jobs.lease("b")["attempts"], 2)
        with self.assertRaises(LeaseLost):
            self.jobs.complete(job_id, "a", {})
        self.jobs.complete(job_id, "b", {})
        self.assertEqual(self.jobs.get(job_id)["status"], "succeeded")

    def test_dead_letter_and_requeue(self):
        job_id, _ = self.jobs.submit("k", {}, "key-1")
        statuses = []
        for _ in range(3):
            self.jobs.lease("w")
            statuses.append(self.jobs.fail(job_id, "w", "down", retryable=True))
            self.env.clock.advance(5)
        self.assertEqual(statuses, ["queued", "queued", "dead_letter"])
        self.assertTrue(self.jobs.requeue(job_id))
        self.assertEqual(self.jobs.lease("w")["attempts"], 1)

    def test_not_retryable_goes_straight_to_dead_letter(self):
        job_id, _ = self.jobs.submit("k", {}, "key-1")
        self.jobs.lease("w")
        self.assertEqual(self.jobs.fail(job_id, "w", "rejected", retryable=False), "dead_letter")


class RunStateMachine(unittest.TestCase):
    def test_transitions(self):
        e = env()
        store = Store(e)
        store.create_run("run-0001", prompts={})
        store.finish_run("run-0001", "answered")
        with self.assertRaises(InvalidTransition):
            store.finish_run("run-0001", "failed")
        store.create_run("run-0002", prompts={})
        with self.assertRaises(InvalidTransition):
            store.finish_run("run-0002", "running")


class Retrieval_(unittest.TestCase):
    def test_deterministic_and_versioned(self):
        class E:
            settings = {"extra_documents": []}

        class E2:
            settings = {"extra_documents": ["injected/community-post.md"]}

        a, va = build(document_paths(E))
        b, vb = build(document_paths(E))
        c, vc = build(document_paths(E2))
        self.assertEqual(va, vb)
        self.assertNotEqual(va, vc)
        self.assertEqual(a, b)


class Edge(unittest.TestCase):
    def test_auth_roles_and_logs_without_text(self):
        e = env()
        app = App(e)
        hdr = {"Authorization": f"Bearer {TOK['ana']}"}
        self.assertEqual(app.handle("POST", "/chat", {}, b"{}")[0], 401)
        self.assertEqual(app.handle("POST", "/approvals/apr-0001", hdr, b"{}")[0], 403)
        status, headers, out = app.handle("POST", "/chat", hdr, json.dumps({"message": Q["trial"]}).encode())
        self.assertEqual((status, out["status"]), (200, "answered"))
        self.assertEqual(headers["X-Request-Id"], out["request_id"])
        self.assertNotIn(Q["trial"], (e.dir / "logs.jsonl").read_text())

    def test_http_round_trip(self):
        e = env()
        server = make_server(App(e), 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/chat"
            req = urllib.request.Request(url, data=json.dumps({"message": Q["paypal"]}).encode(),
                                         headers={"Authorization": f"Bearer {TOK['ana']}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = json.loads(resp.read())
                self.assertEqual((resp.status, body["status"]), (200, "answered"))
                self.assertTrue(resp.headers["X-Request-Id"].startswith("req-"))
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(urllib.request.Request(url, data=b"{}"), timeout=10)
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()
        finally:
            server.shutdown()
            server.server_close()


# Addendum 1 (PROTOCOL-ADDENDUM.md) ----------------------------------------------------------------------

def approved(**overrides):
    """A2's question and the reviewer's approval, in a fresh directory: (env, app, approval id, job id)."""
    import scenarios as S
    return S.approved_refund(tempfile.mkdtemp(), "t", **overrides)


class OneOpenApprovalPerCharge(unittest.TestCase):
    def setUp(self):
        self.env = env()
        self.store = Store(self.env)
        self.tools = Tools(self.env, self.store)
        self.trace = trace(self.env, self.store)

    def offer(self, charge="CH-5502", customer="org-acme"):
        return self.tools.offer_refund(customer, "run-test", charge, self.trace)

    def set_status(self, approval_id, status):
        self.store.db.execute("UPDATE approvals SET status = ? WHERE id = ?", (status, approval_id))

    def test_the_offer_table(self):
        self.assertEqual(self.offer("CH-5401")["outcome"], "refused_not_owned")              # row 1
        first = self.offer()
        self.assertEqual((first["outcome"], first["approval_id"]), ("created", "apr-0001"))  # row 6
        self.assertEqual(self.offer()["outcome"], "duplicate_pending")                       # row 3
        self.set_status("apr-0001", "approved")
        self.assertEqual(self.offer()["outcome"], "duplicate_approved")                      # row 4
        self.set_status("apr-0001", "execution_failed")
        self.assertEqual(self.offer()["outcome"], "duplicate_unresolved")                    # row 5
        self.set_status("apr-0001", "rejected")
        again = self.offer()
        self.assertEqual((again["outcome"], again["approval_id"]), ("created", "apr-0002"))  # a rejection closes only itself
        self.tools.billing.refund("CH-5502", 2000, "k")
        # Addendum 2: open approvals are read before billing, so the open apr-0002 is found first.
        self.assertEqual(self.offer()["outcome"], "duplicate_pending")
        self.set_status("apr-0002", "rejected")
        self.assertEqual(self.offer()["outcome"], "refused_already_refunded")                # billing holds a refund

    def test_an_open_approval_takes_precedence_over_a_refund(self):
        first = self.offer()
        self.set_status(first["approval_id"], "approved")
        self.tools.billing.refund("CH-5502", 2000, "refund:" + first["approval_id"])  # committed; finish not done
        self.assertEqual(self.offer()["outcome"], "duplicate_approved")

    def test_the_index_is_a_backstop(self):
        import sqlite3
        self.offer()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.db.execute("INSERT INTO approvals (id, charge_id, status) VALUES ('apr-9999', 'CH-5502', 'pending')")


class AtomicTransitions(unittest.TestCase):
    def test_finish_rolls_back_both(self):
        import service
        from worker import Worker
        e, app, apr, job = approved()
        w = Worker(e, app.service, "w1")
        j = w.lease()
        result = w.perform(j, w.prepare(j))
        original = service.crash_point
        service.crash_point = lambda name: (_ for _ in ()).throw(RuntimeError("injected"))
        try:
            with self.assertRaises(RuntimeError):
                app.service.finish_refund(j, "w1", result)
        finally:
            service.crash_point = original
        self.assertEqual((app.service.jobs.get(job)["status"], app.service.approval(apr)["status"]), ("running", "approved"))

    def test_dead_letter_hook_in_fail_and_lease(self):
        e, app, apr, job = approved()
        jobs = app.service.jobs
        jobs.lease("w1")
        self.assertEqual(jobs.fail(job, "w1", "charge_disputed", retryable=False), "dead_letter")
        self.assertEqual(app.service.approval(apr)["status"], "execution_failed")
        e2, app2, apr2, job2 = approved(jobs={"max_attempts": 1})
        app2.service.jobs.lease("w1")
        e2.clock.advance(31)
        self.assertIsNone(app2.service.jobs.lease("w2"))
        self.assertEqual((app2.service.jobs.get(job2)["last_error"], app2.service.approval(apr2)["status"]),
                         ("lease_expired_on_last_attempt", "execution_failed"))

    def test_hook_rolls_back_with_the_job(self):
        e, app, apr, job = approved()
        jobs = app.service.jobs
        jobs.lease("w1")
        with self.assertRaises(RuntimeError):
            with jobs.transaction():
                jobs.fail(job, "w1", "charge_disputed", retryable=False)  # the hook ran on this transaction
                raise RuntimeError("forced rollback")
        self.assertEqual((jobs.get(job)["status"], app.service.approval(apr)["status"]), ("running", "approved"))


class ErrorOwners(unittest.TestCase):
    SECRET = "SECRET-TEXT-4242"

    def boom(self, *args, **kwargs):
        raise RuntimeError(self.SECRET)

    def test_edge_catch_all_returns_a_generic_500(self):
        e = env()
        app = App(e)
        app.service.chat = self.boom
        status, _, out = app.handle("POST", "/chat", {"Authorization": f"Bearer {TOK['ana']}"},
                                    json.dumps({"message": Q["trial"]}).encode())
        self.assertEqual((status, out["error"]), (500, "internal_error"))
        self.assertNotIn(self.SECRET, json.dumps(out))
        row = app.store.db.execute("SELECT status, code FROM requests").fetchone()
        self.assertEqual((row["status"], row["code"]), (500, "internal_error"))
        self.assertNotIn(self.SECRET, (e.dir / "logs.jsonl").read_text())

    def test_persistence_failure_still_responds(self):
        e = env()
        app = App(e)
        app.service.chat = self.boom
        real = app.store.db

        class Failing:
            def execute(self, sql, *args):
                if sql.startswith("INSERT INTO requests"):
                    raise OSError("disk full")
                return real.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(real, name)

        app.store.db = Failing()
        status, _, out = app.handle("POST", "/chat", {"Authorization": f"Bearer {TOK['ana']}"},
                                    json.dumps({"message": Q["trial"]}).encode())
        self.assertEqual((status, out["error"]), (500, "internal_error"))
        self.assertEqual(real.execute("SELECT COUNT(*) FROM requests").fetchone()[0], 0)  # no durable record: as bounded

    def test_worker_retries_unknown_errors_not_key_reused(self):
        from worker import Worker, classify
        self.assertEqual(classify(KeyReused("k"))[:2], ("key_reused", False))
        self.assertEqual(classify(RuntimeError(self.SECRET))[:2], ("internal_error", True))
        e, app, apr, job = approved()
        app.service.tools.perform_refund = self.boom
        Worker(e, app.service, "w1").run_once()
        j = app.service.jobs.get(job)
        self.assertEqual((j["status"], j["last_error"]), ("queued", "internal_error"))  # a code, never the message
        events = " ".join(r[0] or "" for r in app.store.db.execute("SELECT detail FROM job_events"))
        self.assertNotIn(self.SECRET, events)

    def test_ollama_errors_become_unavailable(self):
        import http.client

        from providers import OllamaProvider, Unavailable
        p = OllamaProvider("http://localhost:1", "m")
        p._post = lambda *a, **k: (_ for _ in ()).throw(http.client.RemoteDisconnected("gone"))
        with self.assertRaises(Unavailable):
            p.complete("m", "router", [], 1)
        p._post = lambda *a, **k: {"done": True}
        with self.assertRaises(Unavailable):
            p.complete("m", "router", [], 1)

    def test_unscripted_question_over_http_is_a_500(self):
        e = env()
        server = make_server(App(e), 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/chat"
            req = urllib.request.Request(url, data=json.dumps({"message": "Do you have a student discount?"}).encode(),
                                         headers={"Authorization": f"Bearer {TOK['ana']}"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 500)
            self.assertEqual(json.loads(ctx.exception.read())["error"], "internal_error")
            ctx.exception.close()
        finally:
            server.shutdown()
            server.server_close()


class LogGuard(unittest.TestCase):
    def test_refuses_keys_values_and_codes(self):
        from observe import LogViolation
        log = Logger(env())
        log.log("edge", "response", request_id="req-0001", http_status=200, code="answered")
        for bad in ({"args": {"charge_id": "x"}}, {"tool": "my card 4242 4242"}, {"error": "billing is unavailable"},
                    {"reason": "not_a_code"}, {"problem_codes": ["amount $25.00 not in tool results"]}):
            with self.assertRaises(LogViolation):
                log.log("tools", "call", **bad)

    def test_model_chosen_argument_text_never_reaches_the_logs(self):
        e = env()
        store = Store(e)
        t = Trace(e, store, Logger(e), "req-1", "run-1")
        Tools(e, store).call("org-acme", "billing_investigation", "get_refund_status",
                             {"charge_id": "my card 4242 4242 4242 4242, call +1 555 0100"}, t)
        self.assertNotIn("4242", (e.dir / "logs.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
