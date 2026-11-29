"""Record what build 1 of the tool server serves, as a release process would when it evaluates a release
(PROTOCOL-ADDENDUM-1.md, finding 3). Run once, before the v2 code freeze; writes data/part-m-pinned.json.

    ../.venv/bin/python part_m_pin.py
"""

import asyncio
import importlib.metadata
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from mcp import Client, StdioServerParameters

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "data" / "part-m-pinned.json"


async def main():
    if OUT.exists():
        sys.exit(f"{OUT.name} exists; the pin is recorded once")
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "mcp_server.py"), "1"], cwd=str(HERE))
    async with Client(params) as client:
        listing = await client.list_tools()
        info = client.server_info
    from part_m import canon, definitions, sha
    defs = definitions(listing)
    doc = {
        "_note": "What build 1 served at release time (part_m_pin.py). part_m.py compares every build with this file.",
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "mcp": importlib.metadata.version("mcp"),
        "server": {"name": info.name, "version": info.version},
        "definitions": defs,
        "definition_sha256": {d["name"]: sha(canon(d)) for d in defs},
        "tool_list_sha256": sha(canon(defs)),
    }
    OUT.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    print(f"wrote {OUT.relative_to(HERE.parent)}: {sorted(doc['definition_sha256'])}")


if __name__ == "__main__":
    asyncio.run(main())
