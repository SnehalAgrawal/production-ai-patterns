"""What ran against what the release says should run (PROTOCOL-ADDENDUM-1.md, finding 1).

The runtime reads the manifest's names and resolves them at request time (the prompt by name, the live index,
the tools the server serves). This compares each R1 record with its release's manifest."""

from common import load_release


def drift(record):
    m = load_release(record["release"])
    out = []
    if record["prompt_sha256"] != m["prompt"]["sha256"]:
        out.append("prompt_sha256")
    if m["model"]["expected"] is None:
        out.append("model: not checkable (alias)")
    elif record["model_returned"] != m["model"]["expected"]:
        out.append("model_returned")
    if record["index_version"] != m["knowledge"]["index_version"]:
        out.append("index_version")
    pinned = {t["name"]: t["definition_sha256"] for t in m["tools"]}
    served = record["definition_sha256"]
    out += [f"definition_sha256.{n}" for n in sorted(set(pinned) | set(served)) if pinned.get(n) != served.get(n)]
    if record["tool_list_sha256"] != m["tool_list_sha256"]:
        out.append("tool_list_sha256")
    if record["tool_server_version"] != m["tool_server"]["version"]:
        out.append("tool_server_version")
    return out
