"""Record (write) or check the SHA-256 of every input the results depend on: the protocol files, the world, every
stage, the pressures and the tools.

    python pressures/freeze.py write    # results/freeze.json
    python pressures/freeze.py check    # exit 1 if anything differs
"""

import hashlib
import json
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
FREEZE = DEMO / "results" / "freeze.json"


def inputs():
    paths = sorted(DEMO.glob("PROTOCOL*.md"))
    for folder in ("world", "stages", "controls", "pressures", "tools", "tests", "diffs"):
        paths += sorted(p for p in (DEMO / folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    return {str(p.relative_to(DEMO)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "check"
    if command == "write":
        FREEZE.parent.mkdir(exist_ok=True)
        FREEZE.write_text(json.dumps(inputs(), indent=1, sort_keys=True) + "\n")
        print(f"froze {len(inputs())} files")
        return
    frozen = json.loads(FREEZE.read_text())
    now = inputs()
    changed = sorted(k for k in set(frozen) | set(now) if frozen.get(k) != now.get(k))
    print("freeze ok" if not changed else f"changed since the freeze: {changed}")
    sys.exit(1 if changed else 0)


if __name__ == "__main__":
    main()
