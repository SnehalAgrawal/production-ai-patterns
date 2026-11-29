"""Check a run's results against the predictions of PROTOCOL.md (P1 to P8), PROTOCOL-ADDENDUM-1.md (A1 to A4; A1 is
P1 extended to stages 9 to 11) and PROTOCOL-ADDENDUM-2.md (B1 to B7). Determinism (P9, A5, B8) is compare.py.

    python pressures/report.py runs/<time>/results.json
    python pressures/report.py runs/<time>/results.json --negative-control

Every prediction is printed with what was observed. The exit status is 1 if any prediction failed: failed predictions
are reported, never relaxed. With --negative-control, four predictions that held are flipped on purpose; the report
must find all four failing (and so exit 1); a fifth, B3's limit on refusals, is flipped as well.
"""

import json
import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent

P8_PREDICTED = {"app.py": [0, 1, 2, 3, 4, 6, 8], "llm.py": [0, 5, 6, 7, 8], "retrieval.py": [0, 5, 8],
                "checks.py": [0, 3, 5], "records.py": [0, 1], "edge.py": [1], "store.py": [1, 4, 6, 8],
                "metrics.py": [1, 2, 3, 4, 6, 7, 8], "evals.py": [2], "orchestration.py": [3, 4, 5, 6, 7],
                "tools.py": [3, 4, 5], "jobs.py": [8], "worker.py": [8]}


def tool(name, *args):
    proc = subprocess.run([sys.executable, str(DEMO / "tools" / name), *args], capture_output=True, text=True)
    return proc.returncode, proc.stdout


def predictions(results, flip=False):
    cells = results["cells"]

    def obs(stage, pressure, name):
        return cells[f"stage-{stage:02d}/{pressure}"]["observables"][name]["value"]

    stages = sorted({int(k[6:8]) for k in cells})
    pressures = sorted({int(k.split("/p")[1]) for k in cells if "/p" in k})
    out = []

    def add(name, expected, observed, ok):
        out.append({"prediction": name, "expected": expected, "observed": observed, "held": bool(ok)})

    # P1: the matrix is lower-triangular
    for p in pressures:
        expected = {s: s >= p for s in stages}
        if flip and p == 1:
            expected[0] = True
        observed = {s: cells[f"stage-{s:02d}/p{p:02d}"]["passed"] for s in stages}
        add(f"P1 p{p:02d} passes exactly from stage {p}", {s: v for s, v in expected.items()}, observed,
            observed == expected)

    # P2: p05 timings
    first = {s: 2.1 if s <= 2 else 2.5 if s <= 4 else 1.7 for s in stages}
    if flip:
        first[5] = 2.5
    add("P2a q_failed first visible text (s)", first, {s: obs(s, "p05", "a") for s in stages},
        all(obs(s, "p05", "a") == first[s] for s in stages))
    total = {s: None if s <= 2 else 4.0 if s <= 4 else 3.2 for s in stages}
    seen = {s: obs(s, "p05", "b")["total_s"] if obs(s, "p05", "b")["answered"] else None for s in stages}
    add("P2b q_dup total (s), None = not answered", total, seen, seen == total)
    slow = {s: 28.2 if 3 <= s <= 4 else 10.0 for s in stages if s >= 3}
    seen = {s: obs(s, "p05", "c")["total_s"] for s in stages if s >= 3}
    add("P2c q_dup with slow payments (s), stages 3+", slow, seen, seen == slow)

    # P3: outage attempts
    if 0 in stages:
        per = obs(0, "p07", "a")["per_request"]
        add("P3 stage 0: 3 attempts per outage request", 3, per, all(a == 3 for a in per))
    if 6 in stages:
        per = obs(6, "p07", "a")["per_request"]
        statuses = [x[0] for x in obs(6, "p07", "b")]
        add("P3 stage 6: 9 attempts per outage request, each 503", 9, {"attempts": per, "status": statuses},
            all(a == 9 for a in per) and all(s == 503 for s in statuses))
    if 7 in stages:
        a, c = obs(7, "p07", "a"), obs(7, "p07", "c")
        add("P3 stage 7: at most 2 per request and 12 in total", [2, 12], [a["max_attempts"], c["total_attempts"]],
            a["max_attempts"] <= 2 and c["total_attempts"] <= 12)

    # P4: the import on stages 7 and 8
    if 7 in stages:
        up, chat = obs(7, "p08", "a"), obs(7, "p08", "b")
        rate = [f for f in chat["failures"] if f[1] and "rate" in str(f[1])]
        add("P4 stage 7: import 504 at 60 s; a chat turn fails with a rate-limit error",
            {"status": 504, "seconds": 60.0, "rate_limited_chat": ">= 1"},
            {"status": up["status"], "seconds": up["seconds"], "chat_failures": chat["failures"]},
            up["status"] == 504 and up["seconds"] == 60.0 and rate)
    if 8 in stages:
        chat, idx = obs(8, "p08", "b"), obs(8, "p08", "c")
        add("P4 stage 8: no chat failure; tagger >= 121 calls for 120 articles",
            {"chat_failures": 0, "tagger_calls": ">= 121", "articles": 120},
            {"chat_failures": len(chat["failures"]), "tagger_calls": idx["tagger_calls"],
             "articles": idx["distinct_articles"]},
            not chat["failures"] and idx["tagger_calls"] >= 121 and idx["distinct_articles"] == 120)

    # P5: p04 counts on stage 4
    if 4 in stages:
        d = obs(4, "p04", "d")
        refunds = 2 if flip else 1
        add("P5 stage 4: 1 approval, 1 refund, 2 billing refund calls, 0 provider calls",
            {"approvals": 1, "refunds": refunds, "refund_calls": 2, "provider_calls": 0},
            {"approvals": obs(4, "p04", "a")["approvals"], "refunds": d["refunds"],
             "refund_calls": len(d["refund_calls"]), "provider_calls": d["provider_calls"]},
            obs(4, "p04", "a")["approvals"] == 1 and d["refunds"] == refunds and len(d["refund_calls"]) == 2
            and d["provider_calls"] == 0)

    # P6: boundaries
    code, text = tool("fitness.py")
    add("P6 boundaries hold on every stage", "no violations", json.loads(text), code == 0)

    # P7: records, guards, revisit conditions
    code, text = tool("adr.py", "check")
    add("P7 every condition names recorded metrics or is manual; guards hold", "records ok", text.strip(), code == 0)
    code, text = tool("adr.py", "mutate")
    add("P7 every guard stub is caught", "0 missed", text.strip(), code == 0)
    expected = {"R1": True, "R1-control": False, "R2": False, "R3": not flip, "R4": False}
    for name, want in expected.items():
        r = results["revisits"][name]
        add(f"P7 {name}: {r['record']} on stage {r['stage']} after {r['scenario']}", {"triggered": want},
            {"triggered": r["triggered"], "metrics": r["metrics"]}, r["triggered"] is want)

    # P8: files changed per stage, stages 0 to 8
    code, text = tool("stages.py", "brackets")
    brackets = json.loads(text)
    measured = {k: [s for s in v if s <= 8] for k, v in brackets.items()}
    measured = {k: v for k, v in measured.items() if v}
    for name in sorted(set(measured) | set(P8_PREDICTED)):
        why = " (stage 7 added by PROTOCOL-ADDENDUM-2.md, see B6)" if name in ("edge.py", "store.py") else ""
        add(f"P8 {name} changed in stages{why}", P8_PREDICTED.get(name), measured.get(name),
            P8_PREDICTED.get(name) == measured.get(name))

    # A2: R5 triggered; the stage 9 deferral is manual
    if "R5" in results["revisits"]:
        r = results["revisits"]["R5"]
        add(f"A2 R5: {r['record']} on stage {r['stage']} after {r['scenario']}", {"triggered": True},
            {"triggered": r["triggered"], "metrics": r["metrics"]}, r["triggered"] is True)
    code, text = tool("adr.py", "list", "9")
    add("A2 R6: ADR-0009-D1 is a manual check", "deferred, manual", text.strip().splitlines()[-1:],
        "ADR-0009-D1" in text and "manual" in (DEMO / "stages/stage-09/adr/0009-D1-separate-deployment-per-tenant.md")
        .read_text())

    # A3: files whose code changes at stages 9 to 11
    if 11 in stages:
        def at(name):
            return [s for s in brackets.get(name, []) if s >= 9]
        add("A3 llm.py changes at 9 and 10, not 11", [9, 10], at("llm.py"), at("llm.py") == [9, 10])
        for name in ("retrieval.py", "tools.py", "edge.py", "store.py"):
            add(f"A3 {name} changes at stage 9", "includes 9", at(name), 9 in at(name))
        add("A3 a new module for releases at stage 10", "releases.py created at 10", brackets.get("releases.py"),
            brackets.get("releases.py", [None])[0] == 10)
        add("A3 a new module for the audit record at stage 11", "audit.py created at 11", brackets.get("audit.py"),
            brackets.get("audit.py", [None])[0] == 11)
    # B: the recovery wave, PROTOCOL-ADDENDUM-2.md
    control = (results.get("controls") or {}).get("stage-07-before-recovery/p07")
    if 7 in stages and control:
        expected = {s: s >= 7 for s in stages}
        observed = {s: cells[f"stage-{s:02d}/p07"]["passed"] for s in stages}
        add("B1 p07 (with parts d and e) fails on stages 0 to 6, passes from 7", expected, observed, observed == expected)

        def part(o, name):
            return o["observables"][name]

        c_parts = {k: part(control, k)["passed"] for k in "abcde"}
        refused_c = part(control, "d")["value"]["rate_limited_after_recovery"]
        add("B2 control: p07 a, b, c, e pass; d fails with more than 50 refusals",
            {"a": True, "b": True, "c": True, "d": False, "e": True, "refusals": "> 50"},
            dict(c_parts, refusals=refused_c),
            c_parts == {"a": True, "b": True, "c": True, "d": False, "e": True} and refused_c > 50)
        s7 = cells["stage-07/p07"]
        refused_7 = part(s7, "d")["value"]["rate_limited_after_recovery"]
        limit = 10
        add("B3 stage 7: at most 10 refusals after recovery; all 30 answered normally by 10:15",
            {"refusals": f"<= {limit}" if not flip else f"> {limit}", "answered": 30},
            {"refusals": refused_7, "answered": part(s7, "e")["value"]["answered_normally"]},
            (refused_7 <= limit if not flip else refused_7 > limit) and part(s7, "e")["passed"])
        rec_7, rec_c = s7["notes"]["recovery"], control["notes"]["recovery"]
        last_7, last_c = rec_7["last_normal_reply_s_after_recovery"], rec_c["last_normal_reply_s_after_recovery"]
        add("B4 stage 7's last normal reply comes no earlier than the control's (None: not everyone answered)",
            "stage 7 >= control", {"stage-07": last_7, "control": last_c,
                                   "control answered": part(control, "e")["value"]["answered_normally"]},
            last_7 is not None and last_c is not None and last_7 >= last_c)
        w_7, w_c = (r["paid_calls_in_turns_without_a_normal_reply"] for r in (rec_7, rec_c))
        add("B5 fewer paid calls in turns without a normal reply on stage 7 than on the control", "stage 7 < control",
            {"stage-07": w_7, "control": w_c}, w_7 < w_c)
        touched = {name: 7 in brackets.get(name, []) for name in ("edge.py", "store.py", "llm.py", "app.py",
                                                                  "orchestration.py")}
        add("B6 the change touches edge.py, store.py, llm.py, app.py and orchestration.py at stage 7",
            dict.fromkeys(touched, True), touched, all(touched.values()))
        r = results["revisits"]["R1-control"]
        add("B7 R1-control still not triggered after the longer p07", {"triggered": False},
            {"triggered": r["triggered"], "metrics": r["metrics"]}, r["triggered"] is False)
    return out


def main():
    path = Path(sys.argv[1])
    flip = "--negative-control" in sys.argv
    results = json.loads(path.read_text())
    checks = predictions(results, flip=flip)
    for c in checks:
        mark = "held  " if c["held"] else "FAILED"
        print(f"{mark} {c['prediction']}")
        if not c["held"]:
            print(f"         expected {json.dumps(c['expected'], sort_keys=True)}")
            print(f"         observed {json.dumps(c['observed'], sort_keys=True, default=str)[:400]}")
    failed = [c for c in checks if not c["held"]]
    print(f"\n{len(checks) - len(failed)} of {len(checks)} predictions held; {len(failed)} failed")
    if results.get("unhandled"):
        print(f"invalid run: unhandled errors {results['unhandled']}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
