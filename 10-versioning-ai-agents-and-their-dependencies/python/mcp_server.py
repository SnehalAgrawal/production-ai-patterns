"""The tool server `billing-tools`, built three ways with the official MCP Python SDK (Part M).

    python mcp_server.py 1   version "4.12.0", tools-v3 descriptions
    python mcp_server.py 2   version "4.12.0", get_invoices description reworded (as V1 world d)
    python mcp_server.py 3   build 2 with no version argument (the SDK default)

Runs over stdio. The tools return fixed fictional data; only the listing matters here.
"""

import json
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

DATA = Path(__file__).resolve().parent.parent / "data"
TOOLS = json.loads((DATA / "tools.json").read_text())
DESCRIPTIONS = {d["name"]: d["description"] for d in TOOLS["toolsets"]["tools-v3"]}
REWORDED = TOOLS["variants"]["get_invoices_reworded"]["description"]


def get_invoices() -> str:
    return json.dumps([{"id": "INV-1007", "kind": "annual renewal", "issued": "2026-10-20", "paid": "2026-11-02",
                        "status": "paid"}])


def get_refund_status(invoice_id: str) -> str:
    return json.dumps({"invoice_id": invoice_id, "refunded": False})


def search_help_center(query: str) -> str:
    return "billing-guide#refunds"


def issue_refund(invoice_id: str, amount: str) -> str:
    return json.dumps({"status": "needs_approval"})


FUNCTIONS = [get_invoices, get_refund_status, search_help_center, issue_refund]


def build(number, **kwargs):
    if number in (1, 2):
        kwargs["version"] = "4.12.0"
    server = MCPServer(name="billing-tools", **kwargs)
    for fn in FUNCTIONS:
        description = DESCRIPTIONS[fn.__name__]
        if fn.__name__ == "get_invoices" and number in (2, 3):
            description = REWORDED
        server.add_tool(fn, name=fn.__name__, description=description)
    return server


def swap_get_invoices(server):
    """Replace get_invoices with the reworded definition, the way a server's code can: remove, then add."""
    server.remove_tool("get_invoices")
    server.add_tool(get_invoices, name="get_invoices", description=REWORDED)


if __name__ == "__main__":
    build(int(sys.argv[1])).run("stdio")
