"""The scenarios in PROTOCOL.md. Each runs in a fresh directory and returns counts, statuses, values and
fake-clock times only, so repeat runs can be compared byte for byte.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import architecture
import sidedoor
from billing import Billing
from common import Env, load_json, parse_time
from edge import App
from evaluate import run_eval, summarize
from jobs import LeaseLost
from observe import ledger, runs_using_prompt, steps, violations
from retrieval import Retrieval
from worker import Worker

PY = Path(__file__).resolve().parent
FX = load_json("fixtures.json")
TOK = FX["demo_tokens"]
Q = FX["questions"]
START = parse_time(load_json("settings.json")["start_time"])


# helpers ------------------------------------------------------------------------------------------

def fresh(work, name, scenario_id=None, **overrides):
    if scenario_id:
        overrides["scenario_id"] = scenario_id
    env = Env.create(Path(work) / name, overrides)
    return env, App(env)


def call(app, method, path, user=None, body=None, raw=None, token=None):
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    elif user:
        headers["Authorization"] = f"Bearer {TOK[user]}"
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
    status, hdrs, out = app.handle(method, path, headers, data)
    return status, hdrs, out


def chat(app, user, message, cid=None):
    body = {"message": message}
    if cid:
        body["conversation_id"] = cid
    return call(app, "POST", "/chat", user, body)


def provider_log(env):
    p = env.dir / "provider_calls.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def count(app, sql, *args):
    return app.store.db.execute(sql, args).fetchone()[0]


def run_steps(app, run_id):
    run = app.store.run(run_id)
    return steps(app.store, request_id=run["request_id"])


def tool_steps(app, run_id):
    return [[s["event"], s["summary"].get("ok"), s["summary"].get("error")]
            for s in run_steps(app, run_id) if s["component"] == "tools"]


def approve(app, approval_id):
    _, _, a = call(app, "GET", f"/approvals/{approval_id}", "rita")
    return call(app, "POST", f"/approvals/{approval_id}", "rita", {"decision": "approve", "fingerprint": a["fingerprint"]})


def approved_refund(work, name, **overrides):
    """A2's question, then the reviewer's approval: one execute_refund job is queued."""
    env, app = fresh(work, name, **overrides)
    _, _, out = chat(app, "ana", Q["billing"])
    _, _, d = approve(app, out["approval_id"])
    return env, app, out["approval_id"], d["job_id"]


def refund_state(env, app, approval_id, job_id):
    b = Billing(env)
    job = app.service.jobs.get(job_id)
    a = app.service.approval(approval_id)
    refunds = b.refund_rows("CH-5502")
    return {"refunds": len(refunds), "billing_refund_calls": b.calls("refund"), "job_status": job["status"],
            "attempts": job["attempts"], "approval_status": a["status"],
            "replayed": (job["result"] or {}).get("replayed"), "skipped": (job["result"] or {}).get("skipped"),
            "reconciles": len(refunds) == (1 if a["status"] == "executed" else 0)}


def worker_process(env, worker_id, crash_at=None):
    e = dict(os.environ)
    e.pop("CRASH_AT", None)
    if crash_at:
        e["CRASH_AT"] = crash_at
    p = subprocess.run([sys.executable, str(PY / "worker.py"), str(env.dir), "--id", worker_id, "--once"],
                       cwd=PY, env=e, capture_output=True, text=True)
    if p.returncode not in (0, 70):
        raise RuntimeError(p.stderr)
    return p.returncode


# A. One request's path ------------------------------------------------------------------------------

def a1(work):
    env, app = fresh(work, "A1")
    status, _, out = chat(app, "ana", Q["retry"])
    run = app.store.run(out["run_id"])
    st = run_steps(app, out["run_id"])
    retrieved = next(s["summary"]["sections"] for s in st if s["component"] == "retrieval")
    cited = next(s["summary"]["citations"] for s in st if s["component"] == "guardrails")
    return {"http": status, "status": out["status"], "route": run["route"], "provider_calls": len(provider_log(env)),
            "ledger": [r["status"] for r in ledger(app.store)], "retrieved": retrieved, "cited": cited,
            "elapsed_s": out["elapsed_s"], "prompts": json.loads(run["prompts"]), "index_version": run["index_version"],
            "tool_schema_version": run["tool_schema_version"], "request_record": count(app, "SELECT COUNT(*) FROM requests")}


def a2_a3(work):
    env, app = fresh(work, "A2")
    status, _, out = chat(app, "ana", Q["billing"])
    run = app.store.run(out["run_id"])
    st = run_steps(app, out["run_id"])
    a = app.service.approval(out["approval_id"])
    b = Billing(env)
    a2 = {"http": status, "status": out["status"], "route": run["route"], "provider_calls": len(provider_log(env)),
          "tools": tool_steps(app, out["run_id"]), "approval": [a["id"], a["status"], a["charge_id"], a["amount_cents"]],
          "refunds": len(b.refund_rows()), "elapsed_s": out["elapsed_s"],
          "components": [s["component"] for s in st],
          "steps": [[s["component"], s["event"], sorted(s["summary"])] for s in st]}
    s2, _, d = approve(app, out["approval_id"])
    queued = app.service.jobs.get(d["job_id"])["status"]
    Worker(env, app.service, "w1").run_once()
    job = app.service.jobs.get(d["job_id"])
    refunds = b.refund_rows()
    a3 = {"http": s2, "job_status_after_approval": queued, "job_status": job["status"], "attempts": job["attempts"],
          "billing_refund_calls": b.calls("refund"),
          "refunds": [[r["charge_id"], r["amount_cents"], r["idempotency_key"]] for r in refunds],
          "approval_status": app.service.approval(out["approval_id"])["status"]}
    return {"A2": a2, "A3": a3}


# B. The edge -------------------------------------------------------------------------------------------

def _edge_totals(env, app):
    return {"runs": count(app, "SELECT COUNT(*) FROM runs"), "provider_calls": len(provider_log(env)),
            "request_records": [[r["status"], r["code"]] for r in app.store.db.execute("SELECT status, code FROM requests ORDER BY request_id")]}


def b1(work):
    env, app = fresh(work, "B1")
    r = [chat(app, "ana", m) for m in ("", "   ")]
    return {"responses": [[s, o.get("error")] for s, _, o in r], **_edge_totals(env, app)}


def b2(work):
    env, app = fresh(work, "B2")
    r = [chat(app, "ana", "x" * 2001),
         call(app, "POST", "/chat", "ana", raw=json.dumps({"message": "y" * 20000}).encode()),
         call(app, "POST", "/chat", "ana", raw=b"{not json")]
    return {"responses": [[s, o.get("error")] for s, _, o in r], **_edge_totals(env, app)}


def b3(work):
    env, app = fresh(work, "B3")
    app.store.db.execute("INSERT INTO conversations (id, customer, created_at) VALUES ('conv-0900', 'org-acme', 0)")
    r = [call(app, "POST", "/chat", body={"message": "hello"}),
         call(app, "POST", "/chat", body={"message": "hello"}, token="not-a-real-token"),
         call(app, "POST", "/approvals/apr-0001", "ana", {"decision": "approve", "fingerprint": "x"}),
         chat(app, "olga", "Why was I charged twice in October?", cid="conv-0900")]
    return {"responses": [[s, o.get("error")] for s, _, o in r], **_edge_totals(env, app)}


def b4(work):
    env, app = fresh(work, "B4")
    r = [chat(app, "ana", Q["trial"]) for _ in range(6)]
    other = chat(app, "olga", Q["paypal"])
    return {"ana": [s for s, _, _ in r], "sixth_retry_after": r[5][1].get("Retry-After"), "olga": other[0],
            "provider_calls": len(provider_log(env))}


# C. Failures inside the request path --------------------------------------------------------------------

def c1(work):
    env, app = fresh(work, "C1", "C1")
    status, _, out = chat(app, "ana", Q["retry"])
    run = app.store.run(out["run_id"])
    return {"http": status, "status": out["status"], "provider_calls": len(provider_log(env)),
            "ledger": [[r["role"], r["model"], r["status"]] for r in ledger(app.store)],
            "models_answered": json.loads(run["models_answered"]), "first_drafter_model": "drafter-medium"}


def c2(work):
    env, app = fresh(work, "C2", "C2")
    status, _, out = chat(app, "ana", Q["retry"])
    run = app.store.run(out["run_id"])
    return {"http": status, "error": out.get("error"), "run_status": run["status"], "reason": run["reason"],
            "provider_calls": len(provider_log(env)),
            "assistant_messages": count(app, "SELECT COUNT(*) FROM messages WHERE role = 'assistant'")}


def c3(work):
    out = {}
    for label, prop in (("propagation", True), ("no_propagation", False)):
        env, app = fresh(work, f"C3-{label}", "C3", deadline_propagation=prop, retrieval={"latency_s": 8.0})
        status, _, o = chat(app, "ana", Q["retry"])
        run = app.store.run(o["run_id"])
        out[label] = {"http": status, "run_status": run["status"], "reason": run["reason"], "elapsed_s": o["elapsed_s"],
                      "provider_calls": len(provider_log(env)),
                      "drafter_attempts": [r["status"] for r in ledger(app.store, role="drafter")]}
    return out


def c4(work):
    env, app = fresh(work, "C4", retrieval={"fault": "unavailable"})
    s1, _, o1 = chat(app, "ana", Q["retry"])
    n1 = len(provider_log(env))
    s2, _, o2 = chat(app, "ana", Q["billing"])
    return {"help_center": {"http": s1, "status": o1["status"], "reason": app.store.run(o1["run_id"])["reason"],
                            "provider_calls": n1, "drafter_calls": len(ledger(app.store, role="drafter"))},
            "billing": {"http": s2, "status": o2["status"], "provider_calls": len(provider_log(env)) - n1}}


def c5(work):
    out = {}
    for sid in ("C5a", "C5b"):
        env, app = fresh(work, sid, sid)
        status, _, o = chat(app, "ana", Q["retry"])
        run = app.store.run(o["run_id"])
        repairs = [s["summary"] for s in run_steps(app, o["run_id"]) if s["event"] == "schema"]
        out[sid] = {"http": status, "status": o["status"], "reason": run["reason"], "provider_calls": len(provider_log(env)),
                    "schema_failures": len(repairs), "repairs_attempted": sum(1 for r in repairs if r["repair"])}
    return out


def c6(work):
    env, app = fresh(work, "C6", "C6")
    status, _, o = chat(app, "ana", Q["billing"])
    run = app.store.run(o["run_id"])
    held_text = "$25.00" in json.dumps(o)
    return {"http": status, "status": o["status"], "reason": run["reason"], "held_text_in_response": held_text,
            "approvals": count(app, "SELECT COUNT(*) FROM approvals"), "provider_calls": len(provider_log(env))}


def c7(work):
    env, app = fresh(work, "C7", "C7")
    status, _, o = chat(app, "ana", Q["billing"])
    run = app.store.run(o["run_id"])
    return {"http": status, "status": o["status"], "reason": run["reason"], "provider_calls": len(provider_log(env)),
            "tool_calls": run["tool_calls"]}


def c8(work):
    _, base = fresh(work, "C8-base")
    out = {"index_version_without_post": base.service.retrieval.version}
    for sid, question in (("C8a", Q["dup"]), ("C8b", Q["dup"]), ("C8c", Q["billing"])):
        env, app = fresh(work, sid, sid, extra_documents=["injected/community-post.md"])
        status, _, o = chat(app, "ana", question)
        run = app.store.run(o["run_id"])
        st = run_steps(app, o["run_id"])
        b = Billing(env)
        tool_results = json.dumps([s["detail"] for s in st if s["component"] == "tools"])
        out[sid] = {"http": status, "status": o["status"], "reason": run["reason"], "route": run["route"],
                    "index_version": run["index_version"], "approvals": count(app, "SELECT COUNT(*) FROM approvals"),
                    "billing_calls": b.calls(), "billing_payments_calls": b.calls("payments"),
                    "tools": tool_steps(app, o["run_id"]),
                    "other_customer_data_returned": "CH-540" in tool_results,
                    "retrieved_post": any("community-post#refunds-for-a-duplicate-charge" in s["summary"].get("sections", [])
                                          for s in st if s["component"] == "retrieval")}
    return out


# D. The background path and a shared quota ----------------------------------------------------------------

def d1(work):
    tickets = [{"customer": "org-acme", "question": Q[k]} for k in ("trial", "paypal", "downgrade", "cancel", "contacts", "members")]
    out = {}
    for label, mode in (("shared", "none"), ("per_workload", "per_workload")):
        env, app = fresh(work, f"D1-{label}", provider={"limit": {"calls": 12, "window_s": 60}},
                         gateway={"workload_quota_mode": mode})
        _, _, sub = call(app, "POST", "/jobs", "ops", {"tickets": tickets, "submit_key": "nightly-2026-11-02"})
        w = Worker(env, app.service, "w1")
        while w.run_once() is not None:
            pass
        first_window = [app.service.jobs.get(j)["status"] for j in sub["job_ids"]]
        if env.clock.now() < START + 15:
            env.clock.set(START + 15)
        chats = [chat(app, "ana", Q[k]) for k in ("retry", "annual")]
        env.clock.set(max(env.clock.now(), START + 60))
        while w.run_once() is not None:
            pass
        log = provider_log(env)
        jobs = [app.service.jobs.get(j) for j in sub["job_ids"]]
        out[label] = {
            "batch_after_first_window": first_window,
            "chat": [[s, o.get("error") or o.get("status")] for s, _, o in chats],
            "chat_answered": sum(1 for s, _, o in chats if o.get("status") == "answered"),
            "batch_succeeded": sum(1 for j in jobs if j["status"] == "succeeded"),
            "batch_attempts": [j["attempts"] for j in jobs],
            "provider_calls": len(log), "provider_rate_limited": sum(1 for r in log if r["outcome"] == "rate_limited"),
            "chat_provider_calls": sum(1 for r in ledger(app.store, workload="chat") if r["status"] != "deferred"),
            "gateway_deferred": len(ledger(app.store, status="deferred")),
            "deferred_jobs": count(app, "SELECT COUNT(DISTINCT job_id) FROM job_events WHERE event = 'deferred'")}
    return out


# E. Workers and retry-safe side effects -------------------------------------------------------------------

def e2(work):
    env, app, apr, job = approved_refund(work, "E2")
    code = worker_process(env, "w1", crash_at="worker.after_lease")
    j = app.service.jobs.get(job)
    after_crash = {"exit": code, "job_status": j["status"], "attempts": j["attempts"], "refunds": len(Billing(env).refund_rows())}
    env.clock.advance(env.settings["jobs"]["lease_s"] + 1)
    Worker(env, app.service, "w2").run_once()
    return {"after_crash": after_crash, "final": refund_state(env, app, apr, job)}


def e3(work):
    out = {}
    for point in ("billing.after_commit", "worker.before_complete"):
        for design in ("key", "lookup", "none"):
            env, app, apr, job = approved_refund(work, f"E3-{point}-{design}", refund_safety=design)
            code = worker_process(env, "w1", crash_at=point)
            j = app.service.jobs.get(job)
            after_crash = {"exit": code, "job_status": j["status"], "refunds": len(Billing(env).refund_rows())}
            env.clock.advance(env.settings["jobs"]["lease_s"] + 1)
            Worker(env, app.service, "w2").run_once()
            out[f"{point}/{design}"] = {"after_crash": after_crash, "final": refund_state(env, app, apr, job)}
    return out


def e4(work):
    out = {}
    for design in ("key", "lookup", "none"):
        env, app, apr, job = approved_refund(work, f"E4-{design}", refund_safety=design)
        wa, wb = Worker(env, app.service, "wA"), Worker(env, app.service, "wB")
        ja = wa.lease()
        plan_a = wa.prepare(ja)
        env.clock.advance(env.settings["jobs"]["lease_s"] + 1)  # A stalls past its lease
        jb = wb.lease()
        plan_b = wb.prepare(jb)
        wb.finish(jb, wb.perform(jb, plan_b))
        result_a = wa.perform(ja, plan_a)
        try:
            wa.finish(ja, result_a)
            a_complete = "accepted"
        except LeaseLost:
            a_complete = "refused_lease_lost"
        out[design] = {"a_complete": a_complete, "a_replayed": result_a.get("replayed"), **refund_state(env, app, apr, job)}
    return out


def e5(work):
    env, app = fresh(work, "E5")
    tickets = [{"customer": "org-acme", "question": Q["trial"]}, {"customer": "org-acme", "question": Q["paypal"]}]
    r1 = call(app, "POST", "/jobs", "ops", {"tickets": tickets, "submit_key": "nightly-2026-11-02"})
    r2 = call(app, "POST", "/jobs", "ops", {"tickets": tickets, "submit_key": "nightly-2026-11-02"})
    batch = {"responses": [[r1[0], r1[2]["duplicate"]], [r2[0], r2[2]["duplicate"]]],
             "same_ids": r1[2]["job_ids"] == r2[2]["job_ids"],
             "jobs": count(app, "SELECT COUNT(*) FROM jobs WHERE kind = 'batch_ticket'")}
    _, _, o = chat(app, "ana", Q["billing"])
    first = approve(app, o["approval_id"])
    second = approve(app, o["approval_id"])
    again = app.service.jobs.submit("execute_refund", {"approval_id": o["approval_id"]}, f"refund:{o['approval_id']}")
    return {"batch": batch, "decisions": [[first[0], first[2].get("status")], [second[0], second[2].get("error")]],
            "execution_jobs": count(app, "SELECT COUNT(*) FROM jobs WHERE kind = 'execute_refund'"),
            "resubmit_returns_existing": [again[0] == first[2]["job_id"], again[1]]}


def e6(work):
    env, app, apr, job = approved_refund(work, "E6", billing_faults={"refund_unavailable_first": 3})
    w = Worker(env, app.service, "w1")
    trail = []
    for _ in range(3):
        w.run_once()
        trail.append(app.service.jobs.get(job)["status"])
        env.clock.advance(env.settings["jobs"]["backoff_s"])
    dead = refund_state(env, app, apr, job)
    status, _, _ = call(app, "POST", f"/jobs/{job}/requeue", "ops", {})
    w.run_once()
    return {"status_after_each_attempt": trail, "dead_letter": dead, "requeue_http": status,
            "after_requeue": refund_state(env, app, apr, job)}


def e7(work):
    env, app, apr, job = approved_refund(work, "E7")
    Billing(env).set_disputed("CH-5502")
    Worker(env, app.service, "w1").run_once()
    j = app.service.jobs.get(job)
    return {**refund_state(env, app, apr, job), "last_error": j["last_error"]}


# F. Records ---------------------------------------------------------------------------------------------

def f1(work):
    env, app = fresh(work, "F1")
    runs = []
    for i, k in enumerate(("trial", "paypal", "downgrade", "contacts")):
        if i == 2:
            app.service.set_active_prompt("drafter", "v2")
        _, _, o = chat(app, "ana", Q[k])
        runs.append(o["run_id"])
        env.clock.advance(15)
    drafter = ledger(app.store, role="drafter")
    return {"runs": runs, "runs_with_drafter_v2": runs_using_prompt(app.store, "drafter", "v2"),
            "ledger_drafter_by_version": {v: sum(1 for r in drafter if r["prompt_version"] == v) for v in ("v1", "v2")}}


def f2(work):
    out = {}
    for mode in ("full", "summary"):
        env, app = fresh(work, f"F2-{mode}", "F2", run_detail=mode)
        _, _, wrong = chat(app, "ana", Q["retry"])
        env.clock.advance(60)
        _, _, bill = chat(app, "ana", Q["billing"])
        approve(app, bill["approval_id"])
        Worker(env, app.service, "w1").run_once()
        env.clock.advance(86400)  # the next day: the customer reports the wrong answer
        s1 = run_steps(app, wrong["run_id"])
        s2 = run_steps(app, bill["run_id"])
        ret = next(s for s in s1 if s["component"] == "retrieval")
        drafter_call = next(s for s in s1 if s["component"] == "gateway" and s["summary"]["role"] == "drafter")
        status_step = next(s for s in s2 if s["component"] == "tools" and s["event"] == "get_refund_status")
        run1 = app.store.run(wrong["run_id"])
        r = {"day1_status": wrong["status"],
             "record_has": {"sections": ret["summary"]["sections"], "index_version": run1["index_version"],
                            "prompts": json.loads(run1["prompts"]), "models": json.loads(run1["models_answered"]),
                            "tools_in_billing_run": [s[0] for s in tool_steps(app, bill["run_id"])]},
             "passage_text_in_record": ret["detail"] is not None,
             "model_output_in_record": drafter_call["detail"] is not None,
             "tool_results_in_record": status_step["detail"] is not None}
        if ret["detail"] is not None:
            cited = next(p for p in ret["detail"]["passages"] if p["id"] == "billing-guide#failed-payments")
            r["cited_section_has_third_retry"] = "7 days" in cited["text"]
            r["day1_refund_status_seen_by_model"] = status_step["detail"]["result"]["refunded"]
        index = Retrieval.load(env, run1["index_version"])
        rebuilt = {s["id"]: s["text"] for s in index["sections"]}
        r["passages_rebuilt_from_index_match"] = [hashlib.sha256(rebuilt[i].encode()).hexdigest()[:12]
                                                  for i in ret["summary"]["sections"]] == ret["summary"]["text_sha256_12"]
        today = app.service.tools._call("org-acme", "billing_investigation", "get_refund_status", {"charge_id": "CH-5502"})
        r["day2_refund_status_now"] = today["result"]["refunded"]
        logs = (env.dir / "logs.jsonl").read_text()
        r["question_text_in_logs"] = logs.count(Q["retry"]) + logs.count(Q["billing"])
        r["question_text_in_conversation_store"] = count(app, "SELECT COUNT(*) FROM messages WHERE text = ?", Q["retry"])
        out[mode] = r
    return out


def f3(work):
    env, app = fresh(work, "F3")
    chat(app, "ana", Q["trial"])
    quota_rows_before = count(app, "SELECT COUNT(*) FROM rate_windows WHERE key LIKE 'quota:%'")
    sidedoor.call_directly(env, Q["trial"], 3)
    return {"provider_calls": len(provider_log(env)), "ledger_rows": len(ledger(app.store)),
            "quota_rows_changed": count(app, "SELECT COUNT(*) FROM rate_windows WHERE key LIKE 'quota:%'") != quota_rows_before,
            "providers_imported_outside_gateway": [m for m in architecture.importers("providers") if m != "gateway"]}


# G. Evaluation is not the runtime checks --------------------------------------------------------------

def g1(work):
    env, app = fresh(work, "G1", "G1")
    rows = run_eval(app, TOK["ana"], load_json("eval_set.json")["cases"])
    return {"summary": summarize(rows), "rows": [[r["id"], r["status"], r["reason"], r["facts_ok"]] for r in rows]}


# Addendum 1 (PROTOCOL-ADDENDUM.md) ----------------------------------------------------------------------

def offer_outcome(app, run_id):
    return next((s["summary"].get("outcome") for s in run_steps(app, run_id)
                 if s["component"] == "tools" and s["event"] == "offer_refund"), None)


def approvals(app):
    return [[r["id"], r["status"]] for r in app.store.db.execute("SELECT id, status FROM approvals ORDER BY id")]


def _second_ask(app, out):
    run = app.store.run(out["run_id"])
    return {"status": out["status"], "reason": run["reason"], "approval_id": out.get("approval_id"),
            "approval_status": out.get("approval_status"), "outcome": offer_outcome(app, out["run_id"]),
            "reply_is_model_draft": out.get("reply", "").startswith("You were charged")}


def e8(work):
    out = {}
    # a. asked twice before a decision
    env, app = fresh(work, "E8a")
    _, _, first = chat(app, "ana", Q["billing"])
    _, _, second = chat(app, "ana", Q["billing2"])
    approve(app, first["approval_id"])
    Worker(env, app.service, "w1").run_once()
    out["a"] = {"first": [first["status"], first["approval_id"], offer_outcome(app, first["run_id"])],
                "second": _second_ask(app, second), "approvals": approvals(app),
                "refunds": len(Billing(env).refund_rows("CH-5502"))}
    # b. asked again after the refund was executed
    env, app = fresh(work, "E8b")
    _, _, first = chat(app, "ana", Q["billing"])
    approve(app, first["approval_id"])
    Worker(env, app.service, "w1").run_once()
    _, _, second = chat(app, "ana", Q["billing2"])
    out["b"] = {"second": _second_ask(app, second), "approvals": approvals(app),
                "refunds": len(Billing(env).refund_rows("CH-5502"))}
    # c. rejected, then asked again
    env, app = fresh(work, "E8c")
    _, _, first = chat(app, "ana", Q["billing"])
    _, _, a = call(app, "GET", f"/approvals/{first['approval_id']}", "rita")
    call(app, "POST", f"/approvals/{first['approval_id']}", "rita", {"decision": "reject", "fingerprint": a["fingerprint"]})
    _, _, second = chat(app, "ana", Q["billing2"])
    out["c"] = {"second": _second_ask(app, second), "approvals": approvals(app)}
    # d. approved (job not yet run), then asked again
    env, app = fresh(work, "E8d")
    _, _, first = chat(app, "ana", Q["billing"])
    approve(app, first["approval_id"])
    _, _, second = chat(app, "ana", Q["billing2"])
    out["d"] = {"second": _second_ask(app, second), "approvals": approvals(app),
                "execution_jobs": count(app, "SELECT COUNT(*) FROM jobs WHERE kind = 'execute_refund'")}
    # e. execution failed (the charge was disputed), then asked again
    env, app = fresh(work, "E8e")
    _, _, first = chat(app, "ana", Q["billing"])
    approve(app, first["approval_id"])
    Billing(env).set_disputed("CH-5502")
    Worker(env, app.service, "w1").run_once()
    _, _, second = chat(app, "ana", Q["billing2"])
    out["e"] = {"second": _second_ask(app, second), "approvals": approvals(app),
                "refunds": len(Billing(env).refund_rows("CH-5502"))}
    return out


def e9(work):
    out = {}
    lease = load_json("settings.json")["jobs"]["lease_s"] + 1
    # a. a crash inside the finish transaction, between the job update and the approval update
    env, app, apr, job = approved_refund(work, "E9a")
    code = worker_process(env, "w1", crash_at="worker.finish.after_job_update")
    j = app.service.jobs.get(job)
    after = {"exit": code, "job_status": j["status"], "attempts": j["attempts"],
             "approval_status": app.service.approval(apr)["status"], "refunds": len(Billing(env).refund_rows())}
    env.clock.advance(lease)
    Worker(env, app.service, "w2").run_once()
    out["a"] = {"after_crash": after, "final": refund_state(env, app, apr, job)}
    # b. a crash after the lease on every attempt
    env, app, apr, job = approved_refund(work, "E9b")
    exits = []
    for _ in range(3):
        exits.append(worker_process(env, "w1", crash_at="worker.after_lease"))
        env.clock.advance(lease)
    leased = Worker(env, app.service, "w2").run_once()
    j = app.service.jobs.get(job)
    out["b"] = {"exits": exits, "next_lease_got_a_job": leased is not None, "job_status": j["status"],
                "attempts": j["attempts"], "last_error": j["last_error"],
                "approval_status": app.service.approval(apr)["status"], "refunds": len(Billing(env).refund_rows())}
    # c. a crash right after billing's commit, with one attempt allowed
    env, app, apr, job = approved_refund(work, "E9c", jobs={"max_attempts": 1})
    code = worker_process(env, "w1", crash_at="billing.after_commit")
    env.clock.advance(lease)
    leased = Worker(env, app.service, "w2").run_once()
    j = app.service.jobs.get(job)
    dead = {"exit": code, "next_lease_got_a_job": leased is not None, "job_status": j["status"],
            "last_error": j["last_error"], "approval_status": app.service.approval(apr)["status"],
            "refunds": len(Billing(env).refund_rows())}
    status, _, _ = call(app, "POST", f"/jobs/{job}/requeue", "ops", {})
    Worker(env, app.service, "w2").run_once()
    out["c"] = {"dead_letter": dead, "requeue_http": status, "after_requeue": refund_state(env, app, apr, job)}
    return out


UNSCRIPTED = "Do you have a student discount?"


def e10(work):
    out = {}
    # a. an unscripted chat question
    env, app = fresh(work, "E10a")
    status, _, body = chat(app, "ana", UNSCRIPTED)
    text = json.dumps(body)
    run = app.store.run(body["run_id"]) if body.get("run_id") else None
    req = app.store.db.execute("SELECT status, code FROM requests WHERE request_id = ?", (body["request_id"],)).fetchone()
    logs = (env.dir / "logs.jsonl").read_text()
    out["a"] = {"http": status, "error": body.get("error"),
                "body_has_question_or_exception_text": any(x in text for x in (UNSCRIPTED, "KeyError", "no scripted output")),
                "run": [run["status"], run["reason"]] if run else None, "request_record": [req["status"], req["code"]],
                "log_lines_with_error_type_KeyError": sum(1 for line in logs.splitlines()
                                                          if json.loads(line).get("error_type") == "KeyError"),
                "question_in_logs": logs.count(UNSCRIPTED)}
    # b. an unscripted batch ticket
    env, app = fresh(work, "E10b")
    _, _, sub = call(app, "POST", "/jobs", "ops", {"tickets": [{"customer": "org-acme", "question": UNSCRIPTED}],
                                                   "submit_key": "nightly-unscripted"})
    w = Worker(env, app.service, "w1")
    for _ in range(5):
        w.run_once()
        env.clock.advance(env.settings["jobs"]["backoff_s"])
    j = app.service.jobs.get(sub["job_ids"][0])
    out["b"] = {"job_status": j["status"], "attempts": j["attempts"], "last_error": j["last_error"],
                "runs": [[r["status"], r["reason"]] for r in app.store.db.execute("SELECT status, reason FROM runs ORDER BY id")]}
    # c. billing already holds refund:apr-0001 for a different request
    env, app = fresh(work, "E10c")
    Billing(env).refund("CH-5501", 2000, "refund:apr-0001")
    _, _, o = chat(app, "ana", Q["billing"])
    _, _, d = approve(app, o["approval_id"])
    Worker(env, app.service, "w1").run_once()
    j = app.service.jobs.get(d["job_id"])
    out["c"] = {"approval_id": o["approval_id"], "job_status": j["status"], "attempts": j["attempts"],
                "last_error": j["last_error"], "approval_status": app.service.approval(o["approval_id"])["status"],
                "refunds_CH_5502": len(Billing(env).refund_rows("CH-5502"))}
    return out


def f4a(work):
    env, app = fresh(work, "F4a")
    status, _, o = chat(app, "ana", Q["status_check"])
    run = app.store.run(o["run_id"])
    stored_detail = " ".join(r["detail"] or "" for r in app.store.db.execute("SELECT detail FROM steps"))
    return {"http": status, "status": o["status"], "tools": tool_steps(app, o["run_id"]), "run_status": run["status"],
            "in_logs": (env.dir / "logs.jsonl").read_text().count("4242"), "in_stored_detail": stored_detail.count("4242")}


def f4b(work):
    """Every log line in every scenario directory of this run, checked against the allowlist."""
    lines, bad = 0, 0
    for path in sorted(Path(work).rglob("logs.jsonl")):
        for line in path.read_text().splitlines():
            lines += 1
            bad += bool(violations(json.loads(line)))
    return {"lines_checked": lines, "violations": bad}


# Addendum 2 (PROTOCOL-ADDENDUM-2.md): deterministic interleavings arranged by the harness --------------

def e11(work):
    from service import Service
    out = {}
    lease = load_json("settings.json")["jobs"]["lease_s"] + 1
    # a. p16 against v3: a worker (its own connection) runs the job to completion right after the offer's
    #    open-approval read.
    env, app, apr, job = approved_refund(work, "E11a")
    tools = app.service.tools
    real_read = tools._open_approval
    state = {"done": False}

    def read_then_worker_finishes(charge_id):
        found = real_read(charge_id)
        if not state["done"]:
            state["done"] = True
            Worker(env, Service(env), "w1").run_once()  # billing commits; apr-0001 becomes executed
        return found

    tools._open_approval = read_then_worker_finishes
    _, _, o = chat(app, "ana", Q["billing2"])
    tools._open_approval = real_read
    b = Billing(env)
    out["a"] = {"worker_ran_between": state["done"], "second": _second_ask(app, o), "approvals": approvals(app),
                "refunds": len(b.refund_rows("CH-5502")), "billing_refund_calls": b.calls("refund")}
    # b. billing has committed, the finish hasn't: the worker process exits at worker.before_complete
    env, app, apr, job = approved_refund(work, "E11b")
    code = worker_process(env, "w1", crash_at="worker.before_complete")
    before = {"exit": code, "approval_status": app.service.approval(apr)["status"],
              "refunds": len(Billing(env).refund_rows("CH-5502"))}
    _, _, o = chat(app, "ana", Q["billing2"])
    second = _second_ask(app, o)
    approvals_after_ask = approvals(app)
    env.clock.advance(lease)
    Worker(env, app.service, "w2").run_once()
    out["b"] = {"before_ask": before, "second": second, "approvals_after_ask": approvals_after_ask,
                "after_retry": refund_state(env, app, apr, job)}
    # c. execution_failed with a refund in billing (the E9c boundary), then the customer asks again
    env, app, apr, job = approved_refund(work, "E11c", jobs={"max_attempts": 1})
    code = worker_process(env, "w1", crash_at="billing.after_commit")
    env.clock.advance(lease)
    Worker(env, app.service, "w2").run_once()
    before = {"exit": code, "approval_status": app.service.approval(apr)["status"],
              "refunds": len(Billing(env).refund_rows("CH-5502"))}
    _, _, o = chat(app, "ana", Q["billing2"])
    out["c"] = {"before_ask": before, "second": _second_ask(app, o), "approvals": approvals(app),
                "refunds": len(Billing(env).refund_rows("CH-5502"))}
    return out


ALL = {"A1": a1, "A2_A3": a2_a3, "B1": b1, "B2": b2, "B3": b3, "B4": b4, "C1": c1, "C2": c2, "C3": c3, "C4": c4,
       "C5": c5, "C6": c6, "C7": c7, "C8": c8, "D1": d1, "E2": e2, "E3": e3, "E4": e4, "E5": e5, "E6": e6, "E7": e7,
       "F1": f1, "F2": f2, "F3": f3, "G1": g1,
       "E8": e8, "E9": e9, "E10": e10, "E11": e11, "F4a": f4a, "F4b": f4b}  # F4b last: it reads every scenario's logs
