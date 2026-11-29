"""Post-freeze diagnostics 1 (postfreeze/PROTOCOL-POSTFREEZE.md): which part of stage 7's recovery wave does the work.

    python3 postfreeze/diagnostics.py      # writes postfreeze/results-1.json and results-1.txt

Each run copies stages/stage-07 to a temporary directory, changes one thing in the copy, and runs the frozen p07 against
it in its own Python process. Nothing frozen is edited.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent


def replace(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1, (path.name, old)
    path.write_text(text.replace(old, new))


def set_setting(copy, keys, value):
    path = copy / "settings.json"
    settings = json.loads(path.read_text())
    node = settings
    for key in keys[:-1]:
        node = node[key]
    node[keys[-1]] = value
    path.write_text(json.dumps(settings, indent=2) + "\n")


def no_pause(copy):
    replace(copy / "llm.py", "        if admission is not None and admission.pause_left() > 0:\n"
                             "            raise LLMError(\"provider_paused\")\n", "")
    replace(copy / "llm.py", "                if admission is not None:  # the provider's Retry-After counts from when the call "
                             "reached it\n                    admission.rate_limited(row[\"at\"] + error.retry_after, ramp)\n", "")


def seed(k):
    def change(copy):
        replace(copy / "app.py", 'random.Random(f"jitter:{instance}")', f'random.Random(f"jitter:{{instance}}:{k}")')
    return change


def count_admissions(copy):
    path = copy / "store.py"
    replace(path, "import sqlite3\n", "import sqlite3\n\nCOUNTS = {\"admitted_in_ramp\": 0, \"refused_by_ramp\": 0, "
                                      "\"refused_by_pause\": 0}\n")
    replace(path, "            if until is not None and now < until:\n                self.db.execute(\"COMMIT\")\n"
                  "                return False, until - now\n",
            "            if until is not None and now < until:\n                COUNTS[\"refused_by_pause\"] += 1\n"
            "                self.db.execute(\"COMMIT\")\n                return False, until - now\n")
    replace(path, "            admitted = state[\"admitted\"] < rate\n",
            "            admitted = state[\"admitted\"] < rate\n"
            "            COUNTS[\"admitted_in_ramp\" if admitted else \"refused_by_ramp\"] += 1\n")


RUNS = [("D0 as frozen", None),
        ("D1 no ramp", lambda c: set_setting(c, ["recovery", "ramp", "end"], 1)),
        ("D2 no jitter", lambda c: set_setting(c, ["recovery", "jitter_s"], 0)),
        ("D3 no shared pause", no_pause),
        *[(f"D4 jitter seed {k}", seed(k)) for k in range(1, 13)],
        ("D5 admissions counted", count_admissions)]

ONE = """
import json, sys, tempfile
sys.path.insert(0, {pressures!r})
from harness import Env
import p07
with tempfile.TemporaryDirectory() as workdir:
    env = Env(7, workdir, stage_dir={copy!r})
    out = p07.run(env)
    import store
    out["admission_counts"] = getattr(store, "COUNTS", None)
print(json.dumps(out, sort_keys=True, default=str))
"""


def run(name, change):
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "stage-07"
        shutil.copytree(DEMO / "stages" / "stage-07", copy, ignore=shutil.ignore_patterns("__pycache__"))
        if change:
            change(copy)
        code = ONE.format(pressures=str(DEMO / "pressures"), copy=str(copy))
        proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise SystemExit(f"{name}: {proc.stderr[-2000:]}")
        out = json.loads(proc.stdout)
    obs, rec = out["observables"], out["notes"]["recovery"]
    return {"run": name, "d_passed": obs["d"]["passed"], "e_passed": obs["e"]["passed"],
            "refusals_after_recovery": obs["d"]["value"]["rate_limited_after_recovery"],
            "answered": obs["e"]["value"]["answered_normally"],
            "last_normal_reply_s": rec["last_normal_reply_s_after_recovery"],
            "paid_calls_without_normal_reply": rec["paid_calls_in_turns_without_a_normal_reply"],
            "peak_attempts_in_a_second": rec["peak_attempts_in_a_second"], "sends": rec["sends"],
            "admission_counts": out.get("admission_counts")}


def main():
    rows = [run(name, change) for name, change in RUNS]
    d0 = rows[0]
    reproduced = (d0["refusals_after_recovery"], d0["answered"], d0["last_normal_reply_s"]) == (4, 30, 190.8)
    seeds = [r for r in rows if r["run"].startswith("D4")]
    summary = {"d0_reproduces_reported": reproduced,
               "seeds_passing_d_and_e": sum(1 for r in seeds if r["d_passed"] and r["e_passed"]),
               "seeds": len(seeds),
               "seed_refusals_range": [min(r["refusals_after_recovery"] for r in seeds),
                                       max(r["refusals_after_recovery"] for r in seeds)],
               "seed_last_reply_range_s": [min(r["last_normal_reply_s"] or 1e9 for r in seeds),
                                           max(r["last_normal_reply_s"] or 0 for r in seeds)]}
    (HERE / "results-1.json").write_text(json.dumps({"summary": summary, "runs": rows}, indent=1, sort_keys=True) + "\n")
    lines = [f"{'run':<24} {'d':>4} {'e':>4} {'refused':>8} {'answered':>9} {'last (s)':>9} {'wasted':>7} {'peak':>5} "
             f"{'sends':>6}  admissions"]
    for r in rows:
        lines.append(f"{r['run']:<24} {'pass' if r['d_passed'] else 'fail':>4} {'pass' if r['e_passed'] else 'fail':>4} "
                     f"{r['refusals_after_recovery']:>8} {r['answered']:>9} {str(r['last_normal_reply_s']):>9} "
                     f"{r['paid_calls_without_normal_reply']:>7} {r['peak_attempts_in_a_second']:>5} {r['sends']:>6}  "
                     f"{r['admission_counts'] or ''}")
    lines.append(json.dumps(summary, sort_keys=True))
    (HERE / "results-1.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    if not reproduced:
        sys.exit("D0 does not reproduce the reported stage 7 values: nothing here is reported")


if __name__ == "__main__":
    main()
