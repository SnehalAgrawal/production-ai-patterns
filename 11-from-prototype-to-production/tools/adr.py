"""Architecture decision records as data: list them, check them, guard deferrals, and evaluate revisit conditions.

    python tools/adr.py list STAGE        # every record of the stage, with its status
    python tools/adr.py table STAGE       # the deferrals as a table (the article's "What Not to Add Yet")
    python tools/adr.py check [STAGE...]  # each condition names only metrics the stage records; guards hold
    python tools/adr.py mutate [STAGE...] # add a stub of each guarded file to a copy: the guard must fail

A record's header lines are machine-readable:
    Status: accepted | deferred | superseded by ADR-....
    Revisit-check: <metric> <op> <number> [and|or ...]   or   manual: <what a person checks>
    Guards: <file>, <file> | none     (files that must not exist while the record is deferred)
"""

import ast
import json
import operator
import re
import shutil
import sys
import tempfile
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "==": operator.eq}
TERM = re.compile(r"^\s*([a-z0-9_]+)\s*(>=|<=|==|>|<)\s*([0-9.]+)\s*$")


def stage_dir(stage):
    return DEMO / "stages" / f"stage-{int(stage):02d}"


def records(stage_path):
    out = []
    for path in sorted((stage_path / "adr").glob("*.md")):
        text = path.read_text()
        title = text.splitlines()[0].lstrip("# ").strip()
        fields = dict(re.findall(r"^(Status|Stage|Revisit-check|Guards|Supersedes): (.*)$", text, re.M))
        out.append({"file": path.name, "id": title.split(":")[0], "title": title.split(": ", 1)[1],
                    "status": fields.get("Status", ""), "stage": int(fields.get("Stage", "-1")),
                    "check": fields.get("Revisit-check"), "guards": parse_guards(fields.get("Guards")),
                    "revisit_when": section(text, "Revisit when")})
    return out


def section(text, heading):
    match = re.search(rf"^## {heading}\n\n(.*?)(?=\n## |\Z)", text, re.M | re.S)
    return " ".join(match.group(1).split()) if match else None


def parse_guards(value):
    if not value or value.strip() == "none":
        return []
    return [g.strip() for g in value.split(",") if g.strip()]


def catalogue(stage_path):
    """The metric names the stage records, read from metrics.py's CATALOGUE without running it."""
    path = stage_path / "metrics.py"
    if not path.exists():
        return set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "CATALOGUE" for t in node.targets):
            return {k.value for k in node.value.keys}
    return set()


def parse_check(check):
    """Returns ("manual", text) or ("metric", [(joiner, name, op, number), ...])."""
    if check.startswith("manual:"):
        return "manual", check[len("manual:"):].strip()
    terms, joiner = [], None
    for part in re.split(r"\s+(and|or)\s+", check):
        if part in ("and", "or"):
            joiner = part
            continue
        match = TERM.match(part)
        if not match:
            raise ValueError(f"cannot parse {part!r}")
        terms.append((joiner, match.group(1), match.group(2), float(match.group(3))))
    return "metric", terms


def evaluate(check, metrics):
    kind, terms = parse_check(check)
    if kind == "manual":
        return None
    result = None
    for joiner, name, op, number in terms:
        value = OPS[op](metrics[name], number)
        result = value if joiner is None else (result and value if joiner == "and" else result or value)
    return result


def check_stage(stage_path):
    problems = []
    names = catalogue(stage_path)
    for record in records(stage_path):
        if record["status"] == "deferred" or record["check"]:
            if not record["check"]:
                problems.append(f"{record['id']}: deferred without a Revisit-check")
                continue
            try:
                kind, terms = parse_check(record["check"])
            except ValueError as error:
                problems.append(f"{record['id']}: {error}")
                continue
            if kind == "metric":
                unknown = [t[1] for t in terms if t[1] not in names]
                if unknown:
                    problems.append(f"{record['id']}: names metrics this stage doesn't record: {unknown}")
        if record["status"] == "deferred":
            present = [g for g in record["guards"] if (stage_path / g).exists()]
            if present:
                problems.append(f"{record['id']}: deferred, but {present} exists")
    return problems


def mutate_stage(stage_path):
    """For every guarded file of every deferred record, a copy of the stage with a stub of it must fail the check."""
    out = []
    for record in records(stage_path):
        if record["status"] != "deferred":
            continue
        for guard in record["guards"]:
            with tempfile.TemporaryDirectory() as tmp:
                copy = Path(tmp) / stage_path.name
                shutil.copytree(stage_path, copy, ignore=shutil.ignore_patterns("__pycache__"))
                (copy / guard).write_text('"""stub"""\n')
                problems = check_stage(copy)
                caught = any(p.startswith(record["id"] + ":") and guard in p for p in problems)
                out.append({"record": record["id"], "guard": guard, "caught": caught})
    return out


def deferral_table(stage_path):
    rows = [r for r in records(stage_path) if r["status"] == "deferred" or r["status"].startswith("superseded")]
    return [{"id": r["id"], "title": r["title"], "status": r["status"], "check": r["check"],
             "revisit_when": r["revisit_when"]} for r in rows]


def main():
    command, args = sys.argv[1], sys.argv[2:]
    stages = [int(a) for a in args] or sorted(int(p.name.split("-")[1]) for p in (DEMO / "stages").glob("stage-*"))
    if command == "list":
        for record in records(stage_dir(stages[0])):
            print(f"{record['id']:<14} {record['status']:<28} {record['title']}")
    elif command == "table":
        print(json.dumps(deferral_table(stage_dir(stages[0])), indent=1))
    elif command == "check":
        bad = {s: check_stage(stage_dir(s)) for s in stages}
        bad = {s: p for s, p in bad.items() if p}
        print("records ok" if not bad else json.dumps(bad, indent=1))
        sys.exit(1 if bad else 0)
    elif command == "mutate":
        results = {s: mutate_stage(stage_dir(s)) for s in stages}
        missed = [(s, m) for s, ms in results.items() for m in ms if not m["caught"]]
        print(f"{sum(len(m) for m in results.values())} stubs, {len(missed)} missed")
        sys.exit(1 if missed else 0)
    else:
        sys.exit(f"unknown command {command}")


if __name__ == "__main__":
    main()
