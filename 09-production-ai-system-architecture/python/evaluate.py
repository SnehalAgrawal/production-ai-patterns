"""Evaluation: a fixed, labelled set of questions run through the whole system, scored against labels.

    python evaluate.py --provider ollama     Part B (optional): every role on a local model; no predictions

Runtime checks (guardrails) decide what a customer sees, one reply at a time. Evaluation compares replies
with labels written in advance (data/eval_set.json). G1 runs this with scripted answers; Part B with a
real local model. Part B's counts describe one small model on 8 questions, not a quality estimate.
"""

import argparse
import json
import platform
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from common import DEMO, Env, load_json


def fact_matches(answer, alternative):
    """A whole-word, case-insensitive match ("no" doesn't match "know"; "$250" matches "$250")."""
    pattern = r"(?<![\w$])" + re.escape(alternative.lower()) + r"(?!\w)"
    return re.search(pattern, answer.lower()) is not None


def facts_ok(answer, facts):
    return all(any(fact_matches(answer, alt) for alt in group) for group in facts)


def run_eval(app, token, cases, gap_s=15):
    """Run each case through the edge as one customer. Returns one row per case."""
    from observe import steps

    rows = []
    for case in cases:
        status, _, body = app.handle("POST", "/chat", {"Authorization": f"Bearer {token}"},
                                     json.dumps({"message": case["question"]}).encode())
        run = app.store.run(body["run_id"]) if body.get("run_id") else None
        answer = None
        cited = []
        if run:
            for s in steps(app.store, run_id=run["id"]):
                if s["component"] == "guardrails" and s["event"] == "checks":
                    cited = s["summary"].get("citations", [])
            answer = body.get("reply") if body.get("status") == "answered" else None
        shipped = body.get("status") == "answered"
        rows.append({"id": case["id"], "run_id": run["id"] if run else None, "http": status,
                     "route": run["route"] if run else None, "reply": body.get("reply"),
                     "route_expected": case["route"], "status": body.get("status"), "reason": run["reason"] if run else None,
                     "shipped": shipped, "cites_expected_section": case["section"] in cited,
                     "facts_ok": facts_ok(answer, case["facts"]) if shipped and answer else None})
        app.env.clock.advance(gap_s)
    return rows


def summarize(rows):
    shipped = [r for r in rows if r["shipped"]]
    return {"cases": len(rows), "held_or_handed_or_failed": len(rows) - len(shipped), "shipped": len(shipped),
            "shipped_correct": sum(1 for r in shipped if r["facts_ok"]),
            "shipped_wrong": sorted(r["id"] for r in shipped if not r["facts_ok"]),
            "route_correct": sum(1 for r in rows if r["route"] == r["route_expected"])}


def part_b(model):
    from edge import App
    from providers import OllamaProvider

    url = "http://localhost:11434"
    provider = OllamaProvider(url, model)
    info = {"model": model, "digest": provider.digest(), "ollama_version": provider.version(),
            "python": platform.python_version(), "platform": platform.platform(),
            "started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")}
    provider.unload()
    work = Path(tempfile.mkdtemp(prefix="partb-"))
    overrides = {"provider_mode": "ollama", "deadlines_s": {"chat": 600, "batch": 600},
                 "gateway": {"call_timeout_cap_s": 120}}
    env = Env.create(work, overrides)
    t0 = time.monotonic()
    app = App(env)
    rows = run_eval(app, load_json("fixtures.json")["demo_tokens"]["ana"], load_json("eval_set.json")["cases"])
    info["wall_s"] = round(time.monotonic() - t0, 1)
    info["model_calls"] = app.service.gateway.provider.calls
    provider.unload()
    info["finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    from observe import ledger, steps
    for row in rows:  # the raw outputs and checks, written here, so no separate extraction step is needed
        st = steps(app.store, run_id=row["run_id"]) if row["run_id"] else []
        row["raw_model_outputs"] = [s["detail"]["output"] for s in st if s["component"] == "gateway" and s["detail"]]
        row["checks"] = [{**s["summary"], "problems": (s["detail"] or {}).get("problems")}
                         for s in st if s["component"] == "guardrails"]
    led = ledger(app.store)
    return {"environment": info, "rows": rows, "summary": summarize(rows),
            "ledger": [{k: r[k] for k in ("run_id", "role", "model", "answered_by", "status", "input_tokens", "output_tokens")}
                       for r in led]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--provider", choices=["ollama"], required=True)
    p.add_argument("--model", default="llama3.2:3b")
    p.add_argument("--out", default=str(DEMO / "results" / "part-b-ollama.json"))
    a = p.parse_args()
    result = part_b(a.model)
    Path(a.out).parent.mkdir(exist_ok=True)
    Path(a.out).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(json.dumps(result["summary"], indent=1))
    for r in result["rows"]:
        print(r)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    sys.exit(main())
