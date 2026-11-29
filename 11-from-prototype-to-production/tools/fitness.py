"""Boundary checks on each stage's source (prediction P6), read from the syntax tree, without running anything.

- Only llm.py refers to the provider or the SDK stand-in (an attribute named `provider` or `sdk`).
- Only retrieval.py refers to the search service or the help center (`search`, `helpcenter`).
- Only tools.py refers to billing (`billing`, and from stage 9 each tenant's `billings`); before stage 3 nothing does.
- From stage 9, only retrieval.py refers to each tenant's help center (`helpcenters`).

The checks see attribute names. They can't see a call made another way (a raw HTTP client, say).
"""

import ast
import json
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
RULES = {"provider": "llm.py", "sdk": "llm.py", "search": "retrieval.py", "helpcenter": "retrieval.py",
         "helpcenters": "retrieval.py", "billing": "tools.py", "billings": "tools.py"}


def references(path):
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Attribute) and node.attr in RULES:
            found.add(node.attr)
    return found


def check(stage_path):
    violations = []
    for path in sorted(stage_path.glob("*.py")):
        for attr in references(path):
            if path.name != RULES[attr]:
                violations.append(f"{path.name} refers to {attr}")
    return violations


def main():
    stages = sorted((DEMO / "stages").glob("stage-*"))
    results = {s.name: check(s) for s in stages}
    print(json.dumps(results, indent=1))
    sys.exit(1 if any(results.values()) else 0)


if __name__ == "__main__":
    main()
