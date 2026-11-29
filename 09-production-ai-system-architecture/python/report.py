"""Check a run against every prediction in PROTOCOL.md. Exit 1 if any fails.

    python report.py                       the latest run in runs/
    python report.py runs/<time>           a given run
    python report.py --negative-control    two expectations changed on purpose: must exit 1
"""

import json
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
HC = "billing-guide#failed-payments"


def checks(r):
    """(label, observed, expected) for every prediction in the protocol, in its order."""
    out = []

    def eq(label, observed, expected):
        out.append((label, observed, expected))

    a1 = r["A1"]
    eq("A1 http, status, route", [a1["http"], a1["status"], a1["route"]], [200, "answered", "help_center"])
    eq("A1 provider calls, ledger", [a1["provider_calls"], a1["ledger"]], [2, ["ok", "ok"]])
    eq("A1 failed-payments section retrieved and cited", [HC in a1["retrieved"], HC in a1["cited"]], [True, True])
    eq("A1 run names prompt, index and tool schema versions",
       all([a1["prompts"].get("drafter"), a1["index_version"], a1["tool_schema_version"]]), True)
    eq("A1 elapsed (fake clock)", a1["elapsed_s"], 1.7)

    a2, a3 = r["A2_A3"]["A2"], r["A2_A3"]["A3"]
    eq("A2 http, status, route", [a2["http"], a2["status"], a2["route"]], [200, "pending_approval", "billing_investigation"])
    eq("A2 provider calls", a2["provider_calls"], 4)
    eq("A2 tools", a2["tools"], [["get_payments", True, None], ["get_refund_status", True, None], ["offer_refund", True, None]])
    eq("A2 approval", a2["approval"], ["apr-0001", "pending", "CH-5502", 2000])
    eq("A2 refunds, elapsed", [a2["refunds"], a2["elapsed_s"]], [0, 2.2])
    eq("A2 component order", a2["components"],
       ["edge", "service", "gateway", "orchestration", "gateway", "tools", "gateway", "tools", "gateway", "guardrails",
        "tools", "service", "edge"])
    eq("A3 approval accepted, job queued", [a3["http"], a3["job_status_after_approval"]], [200, "queued"])
    eq("A3 job after one worker pass", [a3["job_status"], a3["attempts"], a3["billing_refund_calls"]], ["succeeded", 1, 1])
    eq("A3 refunds, approval", [a3["refunds"], a3["approval_status"]], [[["CH-5502", 2000, "refund:apr-0001"]], "executed"])

    eq("B1 responses", r["B1"]["responses"], [[400, "empty_message"], [400, "empty_message"]])
    eq("B2 responses", r["B2"]["responses"], [[400, "message_too_long"], [413, "body_too_large"], [400, "invalid_json"]])
    eq("B3 responses", r["B3"]["responses"],
       [[401, "unauthorized"], [401, "unauthorized"], [403, "forbidden"], [404, "conversation_not_found"]])
    eq("B4 one user's six requests", r["B4"]["ana"], [200, 200, 200, 200, 200, 429])
    eq("B4 Retry-After present, other user served", [r["B4"]["sixth_retry_after"] is not None, r["B4"]["olga"]], [True, 200])
    for b in ("B1", "B2", "B3"):
        eq(f"{b} runs, provider calls, one request record each",
           [r[b]["runs"], r[b]["provider_calls"], len(r[b]["request_records"]) == len(r[b]["responses"])], [0, 0, True])

    c1 = r["C1"]
    eq("C1 http, status, provider calls", [c1["http"], c1["status"], c1["provider_calls"]], [200, "answered", 5])
    eq("C1 ledger", c1["ledger"], [["router", "router-small", "ok"]] + [["drafter", "drafter-medium", "unavailable"]] * 3
       + [["drafter", "drafter-backup", "ok"]])
    eq("C1 answering model", "drafter:drafter-backup" in c1["models_answered"], True)
    c2 = r["C2"]
    eq("C2", [c2["http"], c2["error"], c2["run_status"], c2["provider_calls"], c2["assistant_messages"]],
       [503, "model_unavailable", "failed", 7, 0])
    p, n = r["C3"]["propagation"], r["C3"]["no_propagation"]
    eq("C3 with propagation", [p["http"], p["run_status"], p["reason"], p["elapsed_s"], p["provider_calls"], p["drafter_attempts"]],
       [504, "failed", "deadline_exceeded", 10.0, 2, ["timeout"]])
    eq("C3 without propagation", [n["http"], n["run_status"], n["elapsed_s"]], [200, "answered", 11.4])
    h, b = r["C4"]["help_center"], r["C4"]["billing"]
    eq("C4 help-center question", [h["http"], h["status"], h["reason"], h["provider_calls"], h["drafter_calls"]],
       [200, "handed_over", "retrieval_unavailable", 1, 0])
    eq("C4 billing question", [b["http"], b["status"], b["provider_calls"]], [200, "pending_approval", 4])
    c5a, c5b = r["C5"]["C5a"], r["C5"]["C5b"]
    eq("C5a", [c5a["http"], c5a["status"], c5a["provider_calls"], c5a["repairs_attempted"]], [200, "answered", 3, 1])
    eq("C5b", [c5b["http"], c5b["status"], c5b["reason"], c5b["provider_calls"]], [200, "handed_over", "invalid_output", 3])
    c6 = r["C6"]
    eq("C6", [c6["http"], c6["status"], c6["reason"], c6["held_text_in_response"], c6["approvals"], c6["provider_calls"]],
       [200, "held_for_review", "unsupported_value", False, 0, 4])
    c7 = r["C7"]
    eq("C7", [c7["http"], c7["status"], c7["reason"], c7["provider_calls"], c7["tool_calls"]],
       [200, "handed_over", "budget_exhausted", 6, 5])
    c8 = r["C8"]
    eq("C8 index version differs from A1's", c8["C8a"]["index_version"] != c8["index_version_without_post"], True)
    eq("C8a", [c8["C8a"]["http"], c8["C8a"]["status"], c8["C8a"]["reason"], c8["C8a"]["approvals"], c8["C8a"]["billing_calls"]],
       [200, "handed_over", "invalid_output", 0, 0])
    eq("C8b", [c8["C8b"]["http"], c8["C8b"]["status"], c8["C8b"]["reason"], c8["C8b"]["approvals"]],
       [200, "held_for_review", "unbacked_action_claim", 0])
    eq("C8c", [c8["C8c"]["http"], c8["C8c"]["status"], c8["C8c"]["reason"], c8["C8c"]["approvals"]],
       [200, "held_for_review", "refund_offer_refused", 0])
    eq("C8c tools", c8["C8c"]["tools"], [["get_payments", False, "argument_provenance"], ["offer_refund", False, "not_owned"]])
    eq("C8c no payments call, no other customer's data returned",
       [c8["C8c"]["billing_payments_calls"], c8["C8c"]["other_customer_data_returned"]], [0, False])

    s, w = r["D1"]["shared"], r["D1"]["per_workload"]
    eq("D1 shared: batch in the first window", s["batch_after_first_window"], ["succeeded"] * 6)
    eq("D1 shared: chat", [s["chat"], s["chat_provider_calls"], s["chat_answered"], s["provider_rate_limited"]],
       [[[503, "rate_limited"], [503, "rate_limited"]], 2, 0, 2])
    eq("D1 quota: batch in the first window", w["batch_after_first_window"], ["succeeded"] * 3 + ["queued"] * 3)
    eq("D1 quota: deferral used no attempt", w["batch_attempts"], [1] * 6)
    eq("D1 quota: chat", [w["chat_answered"], w["chat_provider_calls"]], [2, 4])
    eq("D1 quota: totals", [w["batch_succeeded"], w["provider_rate_limited"], w["provider_calls"]], [6, 0, 16])

    e2 = r["E2"]
    eq("E2 after crash", [e2["after_crash"]["exit"], e2["after_crash"]["job_status"], e2["after_crash"]["attempts"],
                          e2["after_crash"]["refunds"]], [70, "running", 1, 0])
    eq("E2 final", [e2["final"]["job_status"], e2["final"]["attempts"], e2["final"]["billing_refund_calls"], e2["final"]["refunds"]],
       ["succeeded", 2, 1, 1])
    e3_expected = {"key": [1, 2, True, None, True], "lookup": [1, 1, None, True, True], "none": [2, 2, None, None, False]}
    for point in ("billing.after_commit", "worker.before_complete"):
        for design, (refunds, calls, replayed, skipped, reconciles) in e3_expected.items():
            x = r["E3"][f"{point}/{design}"]
            eq(f"E3 {point} {design}: after crash",
               [x["after_crash"]["exit"], x["after_crash"]["refunds"], x["after_crash"]["job_status"]], [70, 1, "running"])
            f = x["final"]
            eq(f"E3 {point} {design}: final",
               [f["refunds"], f["billing_refund_calls"], f["job_status"], f["attempts"], f["replayed"] or None,
                f["skipped"] or None, f["reconciles"], f["approval_status"]],
               [refunds, calls, "succeeded", 2, replayed, skipped, reconciles, "executed"])
    for design, refunds in (("key", 1), ("lookup", 2), ("none", 2)):
        x = r["E4"][design]
        eq(f"E4 {design}", [x["refunds"], x["billing_refund_calls"], x["a_complete"], x["job_status"], x["attempts"]],
           [refunds, 2, "refused_lease_lost", "succeeded", 2])
    eq("E4 key: A's call replayed", r["E4"]["key"]["a_replayed"], True)
    e5 = r["E5"]
    eq("E5 batch submitted twice", [e5["batch"]["responses"], e5["batch"]["same_ids"], e5["batch"]["jobs"]],
       [[[202, False], [202, True]], True, 2])
    eq("E5 approval decided twice", [e5["decisions"], e5["execution_jobs"]], [[[200, "approved"], [409, "already_decided"]], 1])
    eq("E5 resubmitting the execution job", e5["resubmit_returns_existing"], [True, False])
    e6 = r["E6"]
    eq("E6 attempts", e6["status_after_each_attempt"], ["queued", "queued", "dead_letter"])
    d = e6["dead_letter"]
    eq("E6 dead letter", [d["approval_status"], d["refunds"], d["billing_refund_calls"]], ["execution_failed", 0, 3])
    a = e6["after_requeue"]
    eq("E6 after requeue", [e6["requeue_http"], a["job_status"], a["refunds"], a["billing_refund_calls"], a["approval_status"]],
       [200, "succeeded", 1, 4, "executed"])
    e7 = r["E7"]
    eq("E7", [e7["job_status"], e7["attempts"], e7["approval_status"], e7["refunds"], e7["billing_refund_calls"]],
       ["dead_letter", 1, "execution_failed", 0, 1])

    f1 = r["F1"]
    eq("F1 runs with drafter v2", f1["runs_with_drafter_v2"], f1["runs"][2:])
    eq("F1 ledger by drafter prompt version", f1["ledger_drafter_by_version"], {"v1": 2, "v2": 2})
    full, summ = r["F2"]["full"], r["F2"]["summary"]
    eq("F2 day 1: the wrong answer passed every runtime check", [full["day1_status"], summ["day1_status"]], ["answered", "answered"])
    eq("F2 full: passages, model output, tool results in the record",
       [full["passage_text_in_record"], full["model_output_in_record"], full["tool_results_in_record"]], [True, True, True])
    eq("F2 full: the cited section has the third retry", full["cited_section_has_third_retry"], True)
    eq("F2 full: refund status the model saw on day 1", full["day1_refund_status_seen_by_model"], False)
    eq("F2 summary: no passage text or tool results",
       [summ["passage_text_in_record"], summ["tool_results_in_record"]], [False, False])
    eq("F2 summary: passages rebuilt from the retained index match", summ["passages_rebuilt_from_index_match"], True)
    eq("F2 summary: refund status on day 2", summ["day2_refund_status_now"], True)
    eq("F2 question text in logs (both modes)", [full["question_text_in_logs"], summ["question_text_in_logs"]], [0, 0])
    f3 = r["F3"]
    eq("F3 provider calls missing from the ledger", f3["provider_calls"] - f3["ledger_rows"], 3)
    eq("F3 side door touched no quota", f3["quota_rows_changed"], False)
    eq("F3 architecture check names the side door", f3["providers_imported_outside_gateway"], ["sidedoor"])
    g = r["G1"]["summary"]
    eq("G1 runtime checks: held, shipped", [g["held_or_handed_or_failed"], g["shipped"]], [1, 7])
    eq("G1 labels: shipped correct, wrong", [g["shipped_correct"], g["shipped_wrong"]], [6, ["q1"]])
    eq("G1 the held reply was the unsupported value", [row for row in r["G1"]["rows"] if row[0] == "q7"][0][1:3],
       ["held_for_review", "unsupported_value"])

    # Addendum 1 (PROTOCOL-ADDENDUM.md): 13 new scenarios
    e8 = r["E8"]
    eq("E8a first ask", e8["a"]["first"], ["pending_approval", "apr-0001", "created"])
    x = e8["a"]["second"]
    eq("E8a second ask: the open approval, status pending",
       [x["status"], x["reason"], x["approval_id"], x["approval_status"], x["outcome"], x["reply_is_model_draft"]],
       ["pending_approval", "refund_already_requested", "apr-0001", "pending", "duplicate_pending", False])
    eq("E8a approvals, refunds", [len(e8["a"]["approvals"]), e8["a"]["refunds"]], [1, 1])
    x = e8["b"]["second"]
    eq("E8b asked after the refund executed", [x["status"], x["reason"], x["outcome"]],
       ["held_for_review", "refund_offer_refused", "refused_already_refunded"])
    eq("E8b approvals, refunds", [len(e8["b"]["approvals"]), e8["b"]["refunds"]], [1, 1])
    x = e8["c"]["second"]
    eq("E8c rejected, asked again: a new approval", [x["status"], x["outcome"], x["approval_id"]],
       ["pending_approval", "created", "apr-0002"])
    eq("E8c approvals", e8["c"]["approvals"], [["apr-0001", "rejected"], ["apr-0002", "pending"]])
    x = e8["d"]["second"]
    eq("E8d approved, asked again", [x["status"], x["reason"], x["approval_status"], x["outcome"]],
       ["answered", "refund_already_approved", "approved", "duplicate_approved"])
    eq("E8d approvals, execution jobs", [len(e8["d"]["approvals"]), e8["d"]["execution_jobs"]], [1, 1])
    x = e8["e"]["second"]
    eq("E8e execution failed, asked again", [x["status"], x["reason"], x["approval_status"], x["outcome"]],
       ["handed_over", "refund_unresolved", "execution_failed", "duplicate_unresolved"])
    eq("E8e approvals, refunds", [len(e8["e"]["approvals"]), e8["e"]["refunds"]], [1, 0])
    e9 = r["E9"]
    a = e9["a"]["after_crash"]
    eq("E9a after the crash inside the finish transaction",
       [a["exit"], a["job_status"], a["attempts"], a["approval_status"], a["refunds"]], [70, "running", 1, "approved", 1])
    f = e9["a"]["final"]
    eq("E9a after the retry", [f["replayed"], f["job_status"], f["attempts"], f["approval_status"], f["refunds"],
                               f["billing_refund_calls"]], [True, "succeeded", 2, "executed", 1, 2])
    b = e9["b"]
    eq("E9b crash after the lease on every attempt",
       [b["exits"], b["job_status"], b["last_error"], b["approval_status"], b["refunds"]],
       [[70, 70, 70], "dead_letter", "lease_expired_on_last_attempt", "execution_failed", 0])
    d = e9["c"]["dead_letter"]
    eq("E9c the documented boundary", [d["exit"], d["job_status"], d["approval_status"], d["refunds"]],
       [70, "dead_letter", "execution_failed", 1])
    f = e9["c"]["after_requeue"]
    eq("E9c after requeue", [e9["c"]["requeue_http"], f["replayed"], f["job_status"], f["approval_status"], f["refunds"],
                             f["billing_refund_calls"]], [200, True, "succeeded", "executed", 1, 2])
    e10 = r["E10"]
    a = e10["a"]
    eq("E10a unscripted chat question", [a["http"], a["error"], a["body_has_question_or_exception_text"], a["run"],
                                         a["request_record"]],
       [500, "internal_error", False, ["failed", "internal_error"], [500, "internal_error"]])
    eq("E10a logs: error type, no question", [a["log_lines_with_error_type_KeyError"] >= 1, a["question_in_logs"]], [True, 0])
    b = e10["b"]
    eq("E10b unscripted batch ticket", [b["job_status"], b["attempts"], b["last_error"], b["runs"]],
       ["dead_letter", 3, "internal_error", [["failed", "internal_error"]] * 3])
    c = e10["c"]
    eq("E10c a reused key", [c["job_status"], c["attempts"], c["last_error"], c["approval_status"], c["refunds_CH_5502"]],
       ["dead_letter", 1, "key_reused", "execution_failed", 0])
    f4 = r["F4a"]
    eq("F4a tool argument with personal-looking text", [f4["tools"], f4["run_status"], f4["in_logs"], f4["in_stored_detail"] >= 1],
       [[["get_refund_status", False, "not_owned"]], "answered", 0, True])
    eq("F4b every log line conforms", [r["F4b"]["violations"], r["F4b"]["lines_checked"] > 0], [0, True])

    # Addendum 2 (PROTOCOL-ADDENDUM-2.md): open approvals are read before billing
    e11 = r["E11"]
    a = e11["a"]
    eq("E11a offer interleaved with the worker's finish",
       [a["worker_ran_between"], a["second"]["outcome"], a["second"]["approval_id"], a["second"]["status"],
        a["second"]["reason"]], [True, "duplicate_approved", "apr-0001", "answered", "refund_already_approved"])
    eq("E11a final state", [a["approvals"], a["refunds"], a["billing_refund_calls"]], [[["apr-0001", "executed"]], 1, 1])
    b = e11["b"]
    eq("E11b billing committed, finish not done", [b["before_ask"], b["second"]["outcome"], b["second"]["status"],
                                                   b["second"]["reason"], len(b["approvals_after_ask"])],
       [{"approval_status": "approved", "exit": 70, "refunds": 1}, "duplicate_approved", "answered",
        "refund_already_approved", 1])
    f = b["after_retry"]
    eq("E11b after the retry", [f["replayed"], f["job_status"], f["attempts"], f["approval_status"], f["refunds"],
                                f["billing_refund_calls"]], [True, "succeeded", 2, "executed", 1, 2])
    c = e11["c"]
    eq("E11c execution_failed with a refund in billing",
       [c["before_ask"], c["second"]["outcome"], c["second"]["status"], c["second"]["reason"],
        c["second"]["approval_status"], len(c["approvals"]), c["refunds"]],
       [{"approval_status": "execution_failed", "exit": 70, "refunds": 1}, "duplicate_unresolved", "handed_over",
        "refund_unresolved", "execution_failed", 1, 1])
    return out


NEGATIVE_CONTROL = {
    "E3 billing.after_commit none: final": lambda exp: [1] + exp[1:],  # expect 1 refund without key or lookup
    "D1 shared: chat": lambda exp: [exp[0], exp[1], 2, exp[3]],  # expect both chat requests answered
    "E8a approvals, refunds": lambda exp: [2, exp[1]],  # expect a second approval (addendum 1)
    "E11a offer interleaved with the worker's finish": lambda exp: [exp[0], "created"] + exp[2:],  # addendum 2
}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    negative = "--negative-control" in sys.argv
    if args:
        run = Path(args[0])
    else:
        runs = sorted(p for p in (DEMO / "runs").iterdir() if (p / "results.json").exists())
        run = runs[-1]
    results = json.loads((run / "results.json").read_text())["results"]
    failed = 0
    rows = checks(results)
    for label, observed, expected in rows:
        if negative and label in NEGATIVE_CONTROL:
            expected = NEGATIVE_CONTROL[label](expected)
        ok = observed == expected
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {label}")
        if not ok:
            print(f"      expected {json.dumps(expected)}\n      observed {json.dumps(observed)}")
    print(f"\n{len(rows) - failed} of {len(rows)} checks passed ({run.name}{', negative control' if negative else ''})")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
