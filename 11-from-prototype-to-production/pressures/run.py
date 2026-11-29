"""Run every pressure against every stage, each cell in its own process; write the matrix and every observable."""

import argparse
import json
import platform
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEMO = HERE.parent


def stages():
    return sorted(int(p.name.split("-")[1]) for p in (DEMO / "stages").glob("stage-*") if (p / "app.py").exists())


def pressures():
    return sorted(p.stem for p in HERE.glob("p[0-9][0-9].py"))


# The revisit conditions of PROTOCOL.md P7: (name, record, stage, scenario run before reading the stage's metrics)
REVISITS = [("R1", "ADR-0001-D1", 7, "p08"), ("R1-control", "ADR-0001-D1", 7, "p07"),
            ("R2", "ADR-0008", 8, "p08"), ("R3", "ADR-0008", 8, "s_large_import"), ("R4", "ADR-0004-D1", 8, "p04"),
            ("R5", "ADR-0004-D1", 10, "s_slow_approvals")]  # R5: PROTOCOL-ADDENDUM-1.md
# Controls of PROTOCOL-ADDENDUM-2.md: (name, copy in controls/, stage number it stands for, pressure)
CONTROLS = [("stage-07-before-recovery", "stage-07-before-recovery", 7, "p07")]


def cell(stage, pressure, metrics=False, control=None):
    command = [sys.executable, "-I", str(HERE / "run_cell.py"), "--stage", str(stage), "--pressure", pressure]
    if control:
        command += ["--control", control]
    proc = subprocess.run(command + (["--metrics"] if metrics else []), capture_output=True, text=True, cwd=HERE,
                          timeout=900)
    if proc.returncode != 0:
        return {"passed": False, "crashed": True, "stderr": proc.stderr[-2000:]}
    return json.loads(proc.stdout)


def revisits(jobs):
    sys.path.insert(0, str(DEMO / "tools"))
    import adr  # noqa: PLC0415

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        runs = list(pool.map(lambda r: cell(r[2], r[3], metrics=True), REVISITS))
    out = {}
    for (name, record_id, stage, scenario), run in zip(REVISITS, runs):
        record = next(r for r in adr.records(adr.stage_dir(stage)) if r["id"] == record_id)
        metrics = run.get("metrics") or {}
        out[name] = {"record": record_id, "stage": stage, "scenario": scenario, "check": record["check"],
                     "metrics": {t[1]: metrics.get(t[1]) for t in adr.parse_check(record["check"])[1]},
                     "triggered": adr.evaluate(record["check"], metrics) if metrics else None,
                     "scenario_notes": run.get("notes"), "scenario_passed": run.get("passed")}
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only-stages", type=int, nargs="*")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--out", help="write results here instead of runs/<time>/results.json")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--dev", action="store_true", help="skip the freeze check (while changing the code)")
    args = parser.parse_args()
    if not args.dev:
        check = subprocess.run([sys.executable, str(HERE / "freeze.py"), "check"], capture_output=True, text=True)
        print(check.stdout.strip())
        if check.returncode != 0:
            sys.exit("refusing to run: inputs changed since the freeze (use --dev while developing)")
    todo = [(s, p) for s in (args.only_stages if args.only_stages is not None else stages())
            for p in (args.only or pressures())]
    started = time.time()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        outcomes = list(pool.map(lambda sp: cell(*sp), todo))
    results = {f"stage-{s:02d}/{p}": o for (s, p), o in zip(todo, outcomes)}
    out = {"cells": results}
    if not args.only and args.only_stages is None:
        out["revisits"] = revisits(args.jobs)
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            controls = list(pool.map(lambda c: cell(c[2], c[3], control=c[1]), CONTROLS))
        out["controls"] = {f"{name}/{pressure}": o for (name, _, _, pressure), o in zip(CONTROLS, controls)}
    out["unhandled"] = {k: v.get("unhandled_errors") or "crashed" for k, v in {**results, **out.get("controls", {})}.items()
                        if v.get("unhandled_errors") or v.get("crashed")}
    text = json.dumps(out, indent=1, sort_keys=True, default=str)
    if args.out:
        Path(args.out).write_text(text + "\n")
    else:
        folder = DEMO / "runs" / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        folder.mkdir(parents=True)
        (folder / "results.json").write_text(text + "\n")
        (folder / "environment.json").write_text(json.dumps({
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "platform": platform.platform(),
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
            "command": " ".join(sys.argv)}, indent=1) + "\n")
        print(f"wrote {folder.relative_to(DEMO)}")
    ss = sorted({s for s, _ in todo})
    ps = sorted({p for _, p in todo})
    print("       " + " ".join(f"{p:>4}" for p in ps))
    for s in ss:
        row = []
        for p in ps:
            o = results[f"stage-{s:02d}/{p}"]
            mark = "CRSH" if o.get("crashed") else ("pass" if o["passed"] else "fail")
            if o.get("unhandled_errors"):
                mark += "!"
            row.append(f"{mark:>4}")
        print(f"stage {s:02d} " + " ".join(row))
    for name, o in out.get("controls", {}).items():
        print(f"control {name}: {'pass' if o['passed'] else 'fail'} "
              f"{ {k: v['passed'] for k, v in o.get('observables', {}).items()} }")
    for name, r in out.get("revisits", {}).items():
        print(f"{name:<11} {r['record']:<12} stage {r['stage']} after {r['scenario']:<15} triggered={r['triggered']} "
              f"{r['metrics']}")
    print(f"{len(todo)} cells in {time.time() - started:.1f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
