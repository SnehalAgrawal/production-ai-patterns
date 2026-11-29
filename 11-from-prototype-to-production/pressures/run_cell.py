"""Run one pressure against one stage, in this process, and print the result as JSON."""

import argparse
import importlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Env  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", type=int, required=True)
    parser.add_argument("--pressure", required=True)
    parser.add_argument("--metrics", action="store_true", help="after the run, ask the stage for its metrics")
    parser.add_argument("--control", help="run a copy kept in controls/ (e.g. stage-07-before-recovery)")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as workdir:
        control = Path(__file__).resolve().parent.parent / "controls" / args.control if args.control else None
        env = Env(args.stage, workdir, stage_dir=control)
        module = importlib.import_module(args.pressure)
        outcome = module.run(env)
        if args.metrics:
            response = env.call("GET", "/admin/metrics", token="tok-ops")
            outcome["metrics"] = response["body"] if response["status"] == 200 else None
        outcome["unhandled_errors"] = [{k: e[k] for k in ("path", "type")} for e in env.world.errors] + \
            [{"task": name, "type": type(error).__name__} for name, error in env.world.rt.background_errors()]
        outcome["errors_detail"] = [e["traceback"] for e in env.world.errors][:2]
    print(json.dumps(outcome, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
