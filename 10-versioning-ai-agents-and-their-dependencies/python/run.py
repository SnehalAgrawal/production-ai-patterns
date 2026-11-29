"""Run Part A (V1 to V7) and write runs/<time>/results.json and report.txt.

    python run.py              refuse to run if the freeze check fails (after the freeze)
    python run.py --dev        development run: no freeze check, marked as such
"""

import json
import platform
import sys
from datetime import datetime, timezone

import report
import scenarios
from common import DEMO, canon, sha
from freeze import verify


def strip_env(worlds):
    return {name: {"replies": w["replies"], "records": w["records"]} for name, w in worlds.items()}


def main():
    dev = "--dev" in sys.argv
    if not dev:
        problems = verify()
        if problems:
            sys.exit("freeze check failed:\n" + "\n".join(problems))
    v1, worlds = scenarios.v1()
    v4, plan = scenarios.v4()
    results = {
        "V1": v1,
        "V1_records": strip_env(worlds),
        "V2": scenarios.v2(),
        "V3": scenarios.v3(worlds),
        "V4": v4,
        "V5": scenarios.v5(plan),
        "V6": scenarios.v6(),
        "V7": scenarios.v7(),
        "V8": scenarios.v8(worlds),
        "manifest_hashes_bad": scenarios.definitions_hash_check(),
    }
    text, held, total = report.render(results)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = DEMO / "runs" / f"part-a-{stamp}{'-dev' if dev else ''}"
    while out_dir.exists():  # two runs in one second
        out_dir = out_dir.with_name(out_dir.name + "+")
    out_dir.mkdir(parents=True)
    doc = {
        "environment": {"python": platform.python_version(), "platform": platform.platform(), "started": stamp,
                        "dev": dev, "command": " ".join(["python"] + sys.argv)},
        "results": results,
        "results_sha256": sha(canon(results)),
        "held": held, "total": total,
    }
    (out_dir / "results.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    header = (f"Part A, {stamp}{' (development run)' if dev else ''}; Python {platform.python_version()}\n"
              f"results_sha256 {doc['results_sha256']}\n\n")
    (out_dir / "report.txt").write_text(header + text + "\n")
    print(header + text)
    print(f"\nwritten to {out_dir.relative_to(DEMO)}")
    sys.exit(0 if held == total else 1)


if __name__ == "__main__":
    main()
