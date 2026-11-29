"""The stages as snapshots: their diffs, a check that the committed diffs are current, and which stages changed each file.

    python tools/stages.py diffs      # write diffs/NN-MM.diff for each pair of consecutive stages
    python tools/stages.py check      # exit 1 if a committed diff doesn't match the snapshots
    python tools/stages.py brackets   # for each Python file, the stages that created it or changed its code (JSON)
    python tools/stages.py sizes      # lines added and removed per stage and file (JSON)

Only the stage's own files count: Python modules, JSON configuration, and ADRs. Caches are ignored.
"""

import ast
import difflib
import json
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
STAGES = DEMO / "stages"
DIFFS = DEMO / "diffs"


def stage_dirs():
    return sorted(p for p in STAGES.glob("stage-*") if p.is_dir())


def files(stage):
    out = {}
    for path in sorted(stage.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in (".py", ".json", ".md"):
            out[str(path.relative_to(stage))] = path.read_text()
    return out


def diff(a, b):
    fa, fb = files(a), files(b)
    chunks = []
    for name in sorted(set(fa) | set(fb)):
        before, after = fa.get(name), fb.get(name)
        if before == after:
            continue
        chunks.extend(difflib.unified_diff((before or "").splitlines(keepends=True),
                                           (after or "").splitlines(keepends=True),
                                           fromfile=f"{a.name}/{name}" if before is not None else "/dev/null",
                                           tofile=f"{b.name}/{name}" if after is not None else "/dev/null"))
    return "".join(chunks)


def pairs():
    dirs = stage_dirs()
    return list(zip(dirs, dirs[1:]))


def diff_name(a, b):
    return f"{a.name.split('-')[1]}-{b.name.split('-')[1]}.diff"


def changes(a, b):
    """Per file: (lines added, lines removed) going from stage a to stage b; a=None means b was created from nothing."""
    fa = files(a) if a else {}
    fb = files(b)
    out = {}
    for name in sorted(set(fa) | set(fb)):
        before, after = fa.get(name, ""), fb.get(name, "")
        if before == after:
            continue
        added = removed = 0
        for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        out[name] = [added, removed]
    return out


def sizes():
    dirs = stage_dirs()
    return {d.name: changes(prev, d) for prev, d in zip([None, *dirs], dirs)}


def code(text):
    """The module's syntax tree with docstrings removed: a change to it is a change to what the code does."""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
            node.body = body[1:] or [ast.Pass()]
    return ast.dump(tree)


def brackets():
    """For each Python file, the stages that created it or changed its code (docstring-only edits don't count)."""
    out = {}
    dirs = stage_dirs()
    for prev, stage in zip([None, *dirs], dirs):
        before = files(prev) if prev else {}
        for name, text in files(stage).items():
            if name.endswith(".py") and (name not in before or code(before[name]) != code(text)):
                out.setdefault(name, []).append(int(stage.name.split("-")[1]))
    return dict(sorted(out.items()))


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "check"
    if command == "diffs":
        DIFFS.mkdir(exist_ok=True)
        for a, b in pairs():
            (DIFFS / diff_name(a, b)).write_text(diff(a, b))
        print(f"wrote {len(pairs())} diffs")
    elif command == "check":
        stale = [diff_name(a, b) for a, b in pairs()
                 if not (DIFFS / diff_name(a, b)).exists() or (DIFFS / diff_name(a, b)).read_text() != diff(a, b)]
        print("diffs current" if not stale else f"stale or missing: {stale}")
        sys.exit(1 if stale else 0)
    elif command == "brackets":
        print(json.dumps(brackets(), indent=1))
    elif command == "sizes":
        print(json.dumps(sizes(), indent=1))
    else:
        sys.exit(f"unknown command {command}")


if __name__ == "__main__":
    main()
