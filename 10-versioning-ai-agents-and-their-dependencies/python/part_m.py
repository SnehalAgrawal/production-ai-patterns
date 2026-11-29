"""Part M: the real MCP Python SDK (mcp 2.3.0). What a client sees as the server's version, whether a hash of the
served tool definitions catches a reworded description, and what a client's response cache does after the server
changes (PROTOCOL.md, Part M; PROTOCOL-ADDENDUM-1.md, findings 3 and 14).

    ../.venv/bin/python part_m.py [--dev]

Writes runs/part-m-<time>/part-m.json and report.txt.
"""

import asyncio
import hashlib
import importlib.metadata
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

import anyio
from mcp import Client, StdioServerParameters
from mcp.client.caching import CacheConfig
from mcp.server.caching import CacheHint
from mcp.server.subscriptions import InMemorySubscriptionBus, ToolsListChanged

import mcp_server

HERE = Path(__file__).resolve().parent
DEMO = HERE.parent
T0 = 1_796_000_000.0  # fixed epoch for the fake cache clock
TOOLS = json.loads((DEMO / "data" / "tools.json").read_text())


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def definitions(listing):
    """The fields the hash covers: name, description, input schema (not title, annotations or _meta)."""
    return sorted(({"name": t.name, "description": t.description, "input_schema": t.input_schema}
                   for t in listing.tools), key=lambda d: d["name"])


def hashes(listing, names_only=False):
    defs = definitions(listing)
    if names_only:
        defs = [{"name": d["name"]} for d in defs]
    return {d["name"]: sha(canon(d)) for d in defs}, sha(canon(defs))


def protocol_version(client):
    return getattr(client.session, "protocol_version", None)


async def host_call(client, listing, pinned, mode):
    """A host that compares the served definitions with the pinned ones, then calls get_invoices (or doesn't)."""
    per_tool, _ = hashes(listing)
    differing = sorted(n for n in set(per_tool) | set(pinned["definition_sha256"])
                       if per_tool.get(n) != pinned["definition_sha256"].get(n))
    calls = 0
    if not differing or mode == "flag":
        await client.call_tool("get_invoices", {})
        calls = 1
    return {"differs_from_pinned": differing, "tool_calls_made": calls,
            "decision": ("refused: tool_definition_mismatch" if differing and mode == "refuse"
                         else (f"called, flagged {differing}" if differing else "called"))}


async def m1():
    pinned = json.loads((DEMO / "data" / "part-m-pinned.json").read_text())
    expected_desc = {d["name"]: d["description"] for d in TOOLS["toolsets"]["tools-v3"]}
    reworded = TOOLS["variants"]["get_invoices_reworded"]["description"]
    out = {}
    for build in (1, 2, 3):
        params = StdioServerParameters(command=sys.executable, args=[str(HERE / "mcp_server.py"), str(build)],
                                       cwd=str(HERE))
        row = {}
        for mode in ("refuse", "flag"):
            async with Client(params) as client:
                info = client.server_info
                listing = await client.list_tools()
                if mode == "refuse":
                    per_tool, list_hash = hashes(listing)
                    names_per_tool, names_hash = hashes(listing, names_only=True)
                    served_desc = {d["name"]: d["description"] for d in definitions(listing)}
                    row.update({
                        "server_info_version": None if info is None else info.version,
                        "server_info_name": None if info is None else info.name,
                        "protocol_version": protocol_version(client),
                        "tools": sorted(per_tool),
                        "definition_sha256": per_tool, "tool_list_sha256": list_hash,
                        "ttl_ms": listing.ttl_ms,
                        "descriptions_differing_from_tools_json": sorted(
                            n for n in served_desc if served_desc[n] != expected_desc.get(n)),
                        "get_invoices_is_the_reworded_variant": served_desc["get_invoices"] == reworded,
                        "NC3_names_only_matches_pinned": names_hash == sha(canon(
                            [{"name": d["name"]} for d in pinned["definitions"]])),
                    })
                row[mode] = await host_call(client, listing, pinned, mode)
        out[build] = row
    return out


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return T0 + self.t


def desc(listing):
    return next(t.description for t in listing.tools if t.name == "get_invoices")


async def m2(variant):
    """a: hint 300000; b: SDK default hint; c: hint + listen + notification; e: hint + listen, no notification;
    d: hint, the client's default CacheConfig and the real clock."""
    clock = FakeClock()
    kwargs = {}
    bus = None
    if variant in ("a", "c", "d", "e"):
        kwargs["cache_hints"] = {"tools/list": CacheHint(ttl_ms=300000)}
    if variant in ("c", "e"):
        bus = InMemorySubscriptionBus()
        kwargs["subscriptions"] = bus
    server = mcp_server.build(1, **kwargs)
    seen = []
    client_kwargs = {} if variant == "d" else {"cache": CacheConfig(clock=clock)}
    async with Client(server, **client_kwargs) as client:
        proto = protocol_version(client)
        first = await client.list_tools()
        seen.append({"t": 0, "description": desc(first), "ttl_ms": first.ttl_ms})
        if variant == "d":
            mcp_server.swap_get_invoices(server)
            second = await client.list_tools()
            seen.append({"t": "immediately after the swap (real clock)", "description": desc(second),
                         "ttl_ms": second.ttl_ms})
        elif variant in ("c", "e"):
            async with client.listen(tools_list_changed=True) as sub:
                clock.t = 60
                mcp_server.swap_get_invoices(server)
                if variant == "c":
                    await bus.publish(ToolsListChanged())
                event = None
                with anyio.move_on_after(5):
                    async for ev in sub:
                        event = type(ev).__name__
                        break
                clock.t = 120
                second = await client.list_tools()
                seen.append({"t": 120, "description": desc(second), "ttl_ms": second.ttl_ms, "event": event})
        else:
            clock.t = 60
            mcp_server.swap_get_invoices(server)
            clock.t = 120
            second = await client.list_tools()
            seen.append({"t": 120, "description": desc(second), "ttl_ms": second.ttl_ms})
        if variant != "d":
            clock.t = 301
            third = await client.list_tools()
            seen.append({"t": 301, "description": desc(third), "ttl_ms": third.ttl_ms})
    old = mcp_server.DESCRIPTIONS["get_invoices"]
    for s in seen:
        s["which"] = "old (tools-v3)" if s["description"] == old else "reworded"
    return {"protocol_version": proto, "listings": seen}


def checks(r):
    rows = []

    def add(name, held, observed):
        rows.append((name, bool(held), observed))

    m = r["M1"]
    add("M1a server_info.version: 4.12.0, 4.12.0, ''",
        [m[b]["server_info_version"] for b in (1, 2, 3)] == ["4.12.0", "4.12.0", ""],
        [m[b]["server_info_version"] for b in (1, 2, 3)])
    add("M1b build 1 matches the pinned file for all four tools (addendum: pinned at release time)",
        m[1]["refuse"]["differs_from_pinned"] == [] and len(m[1]["tools"]) == 4, m[1]["refuse"]["differs_from_pinned"])
    add("M1b builds 2 and 3 differ from the pinned file for get_invoices only",
        m[2]["refuse"]["differs_from_pinned"] == ["get_invoices"] == m[3]["refuse"]["differs_from_pinned"],
        [m[2]["refuse"]["differs_from_pinned"], m[3]["refuse"]["differs_from_pinned"]])
    add("M1b (addendum) descriptions vs data/tools.json: build 1 none differ; builds 2, 3 get_invoices, the reworded "
        "variant",
        m[1]["descriptions_differing_from_tools_json"] == []
        and m[2]["descriptions_differing_from_tools_json"] == ["get_invoices"] == m[3]["descriptions_differing_from_tools_json"]
        and m[2]["get_invoices_is_the_reworded_variant"] and m[3]["get_invoices_is_the_reworded_variant"],
        [m[b]["descriptions_differing_from_tools_json"] for b in (1, 2, 3)])
    add("M1b (addendum) refuse mode: tool calls 1, 0, 0",
        [m[b]["refuse"]["tool_calls_made"] for b in (1, 2, 3)] == [1, 0, 0],
        [m[b]["refuse"]["decision"] for b in (1, 2, 3)])
    add("M1b (addendum) flag mode: tool calls 1, 1, 1; flags [], [get_invoices], [get_invoices]",
        [m[b]["flag"]["tool_calls_made"] for b in (1, 2, 3)] == [1, 1, 1]
        and [m[b]["flag"]["differs_from_pinned"] for b in (1, 2, 3)] == [[], ["get_invoices"], ["get_invoices"]],
        [m[b]["flag"]["decision"] for b in (1, 2, 3)])
    add("NC3 names-only hashing: builds 2 and 3 'match'",
        m[2]["NC3_names_only_matches_pinned"] and m[3]["NC3_names_only_matches_pinned"],
        [m[2]["NC3_names_only_matches_pinned"], m[3]["NC3_names_only_matches_pinned"]])

    def which(v):
        return [s["which"] for s in r[v]["listings"]]

    add("M2a ttl 300000: t=0 old, t=120 old (cached), t=301 reworded",
        which("M2a") == ["old (tools-v3)", "old (tools-v3)", "reworded"], which("M2a"))
    add("M2b SDK default (ttl 0): t=120 reworded", which("M2b")[1] == "reworded", which("M2b"))
    add("M2c ttl 300000 + listen + notification: t=120 reworded", which("M2c")[1] == "reworded",
        which("M2c") + [r["M2c"]["listings"][1].get("event")])
    add("M2d (addendum) the client's default CacheConfig, real clock: old right after the swap",
        which("M2d") == ["old (tools-v3)", "old (tools-v3)"], which("M2d"))
    add("M2e (addendum) listening, no notification: t=120 old, no event",
        which("M2e")[1] == "old (tools-v3)" and r["M2e"]["listings"][1].get("event") is None,
        which("M2e") + [r["M2e"]["listings"][1].get("event")])
    return rows


def main():
    dev = "--dev" in sys.argv
    if not dev:
        sys.path.insert(0, str(HERE))
        from freeze import verify
        problems = verify()
        if problems:
            sys.exit("freeze check failed:\n" + "\n".join(problems))
    results = {"M1": asyncio.run(m1())}
    for v in "abcde":
        results[f"M2{v}"] = asyncio.run(m2(v))
    rows = checks(results)
    held = sum(ok for _, ok, _ in rows)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = DEMO / "runs" / f"part-m-{stamp}{'-dev' if dev else ''}"
    while out_dir.exists():  # two runs in one second
        out_dir = out_dir.with_name(out_dir.name + "+")
    out_dir.mkdir(parents=True)
    saved = dict(results, M1={str(k): v for k, v in results["M1"].items()})
    doc = {"environment": {"python": platform.python_version(), "platform": platform.platform(),
                           "mcp": importlib.metadata.version("mcp"), "mcp_types": importlib.metadata.version("mcp-types"),
                           "started": stamp, "dev": dev},
           "results": saved, "results_sha256": sha(canon(saved)), "held": held, "total": len(rows)}
    (out_dir / "part-m.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    text = "\n".join(f"{'held ' if ok else 'MISSED'}  {n}  ->  {o}" for n, ok, o in rows)
    header = (f"Part M, {stamp}{' (development run)' if dev else ''}; Python {platform.python_version()}, "
              f"mcp {doc['environment']['mcp']}\nresults_sha256 {doc['results_sha256']}\n\n")
    (out_dir / "report.txt").write_text(header + text + f"\n\n{held}/{len(rows)} predictions held\n")
    print(header + text + f"\n\n{held}/{len(rows)} predictions held\nwritten to {out_dir.relative_to(DEMO)}")
    sys.exit(0 if held == len(rows) else 1)


if __name__ == "__main__":
    main()
