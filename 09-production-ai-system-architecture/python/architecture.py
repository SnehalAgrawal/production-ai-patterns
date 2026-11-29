"""Which modules import which: the boundaries as a check (used by test_architecture.py and scenario F3)."""

import ast
from pathlib import Path

PYTHON = Path(__file__).resolve().parent
HARNESS = {"scenarios", "run", "report", "freeze", "compare", "evaluate", "architecture"}


def imports(path):
    tree = ast.parse(path.read_text())
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module.split(".")[0])
    return out


def modules(include_harness=False):
    for path in sorted(PYTHON.glob("*.py")):
        name = path.stem
        if name.startswith("test_") or (name in HARNESS and not include_harness):
            continue
        yield name, path


def importers(target):
    """The application modules (not tests or the run harness) that import `target`."""
    return sorted(name for name, path in modules() if target in imports(path))


def reads_env(prefixes=("MODEL_", "OLLAMA_")):
    """Application modules whose source mentions a provider environment variable."""
    return sorted(name for name, path in modules() if any(p in path.read_text() for p in prefixes))
