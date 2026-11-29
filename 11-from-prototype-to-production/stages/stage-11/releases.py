"""Releases: a manifest that pins everything that shapes an answer, and the rules for serving one.

A manifest names:
- the prompt version for each role, and the model snapshot for each role;
- the tool schemas (SHA-256 of their declaration) and the workflow code (SHA-256 of this stage's modules);
- each tenant's index version, and the evaluation set it was checked against (SHA-256).

A release is a manifest with an id and a state: evaluating, canary, active, refused, or superseded. A candidate that
passes the gate serves a share of *new conversations* (assigned by a hash of the conversation id, so a conversation
never changes release mid-way), then is promoted. Activating any earlier release is a change of reference, after a
preflight: no model it names may be retired, and every tenant's index it names must still exist.
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from tools import SCHEMAS

HERE = Path(__file__).resolve().parent


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else json.dumps(data, sort_keys=True).encode()).hexdigest()


def code_sha():
    return sha(b"".join(p.name.encode() + p.read_bytes() for p in sorted(HERE.glob("*.py"))))


def build(prompts, models, index_versions, eval_set_sha):
    return {"prompts": dict(sorted(prompts.items())), "models": dict(sorted(models.items())),
            "tool_schemas_sha256": sha({k: sorted(v) for k, v in SCHEMAS.items()}), "code_sha256": code_sha(),
            "index_versions": dict(sorted(index_versions.items())), "eval_set_sha256": eval_set_sha}


def in_canary(conversation_id, share_pct):
    return int(hashlib.sha256(conversation_id.encode()).hexdigest()[:8], 16) % 100 < share_pct


def preflight(manifest, retirements, now, index_exists):
    problems = []
    for role, model in manifest["models"].items():
        retires = retirements.get(model)
        if retires and now >= datetime.fromisoformat(retires.replace("Z", "+00:00")).timestamp():
            problems.append(f"{role}: {model} is retired")
    for tenant in manifest["index_versions"]:
        if not index_exists(tenant):
            problems.append(f"index for {tenant} is missing")
    return problems
