"""Shared helpers: paths, canonical JSON, hashing, the frozen data."""

import hashlib
import json
from datetime import date
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
DATA = DEMO / "data"


def canon(obj):
    """Canonical JSON, as PROTOCOL.md defines it."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sha_obj(obj):
    return sha(canon(obj))


def load(name):
    return json.loads((DATA / name).read_text())


def load_release(release_id):
    return json.loads((DATA / "releases" / f"{release_id}.json").read_text())


def all_releases():
    return {p.stem: json.loads(p.read_text()) for p in sorted((DATA / "releases").glob("*.json"))}


def load_index(version):
    return json.loads((DATA / "help_center" / f"{version}.json").read_text())


def days_between(start, end):
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def definition_hash(definition):
    return sha_obj({"name": definition["name"], "description": definition["description"],
                    "input_schema": definition["input_schema"]})


def tool_list_hash(definitions):
    return sha_obj(sorted(({"name": d["name"], "description": d["description"], "input_schema": d["input_schema"]}
                           for d in definitions), key=lambda d: d["name"]))
