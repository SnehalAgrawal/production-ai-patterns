"""Part B (optional): what a local runtime reports when a tag is moved to a different model file.

Run through part_b.sh, which takes the shared Ollama lock and checks isolation. Steps (PROTOCOL.md, Part B):
point a temporary tag `support-model:latest` at llama3.2:1b, send 3 requests, point it at llama3.2:3b, send 3,
remove the tag. Records each response's `model` field and the digest /api/tags gives for the tag.
"""

import json
import platform
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone

from common import DEMO, canon, sha

BASE = "http://127.0.0.1:11434"
TAG = "support-model:latest"
QUESTION = "In one sentence: can an annual renewal paid 27 days ago be refunded if the window is 30 days?"


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as r:
        return json.loads(r.read())


def digest_of(name):
    for m in get("/api/tags")["models"]:
        if m["name"] == name:
            return m["digest"]
    return None


def unload(model):
    post("/api/generate", {"model": model, "keep_alive": 0})


def chat():
    r = post("/api/chat", {"model": TAG, "messages": [{"role": "user", "content": QUESTION}], "stream": False,
                           "keep_alive": 0, "options": {"temperature": 0, "seed": 42, "num_predict": 64}})
    return {"model_field": r.get("model"), "reply": r["message"]["content"]}


def main():
    if digest_of(TAG) is not None:
        sys.exit(f"{TAG} already exists; not touching it")
    version = get("/api/version")["version"]
    sources = {"llama3.2:1b": digest_of("llama3.2:1b"), "llama3.2:3b": digest_of("llama3.2:3b")}
    for m in sources:
        unload(m)
    steps = []
    try:
        for source in ("llama3.2:1b", "llama3.2:3b"):
            subprocess.run(["ollama", "cp", source, TAG], check=True, capture_output=True)
            tag_digest = digest_of(TAG)
            replies = [chat() for _ in range(3)]
            steps.append({"tag_points_at": source, "tag_digest": tag_digest, "source_digest": sources[source],
                          "responses": replies})
            unload(TAG)
    finally:
        subprocess.run(["ollama", "rm", TAG], capture_output=True)
        for m in sources:
            unload(m)
    results = {"ollama": version, "tag": TAG, "steps": steps, "tag_removed": digest_of(TAG) is None}
    fields = [r["model_field"] for s in steps for r in s["responses"]]
    rows = [
        ("response model field is the tag in all 6 responses", fields == [TAG] * 6, fields),
        ("the tag's digest changed between the steps", steps[0]["tag_digest"] != steps[1]["tag_digest"],
         [s["tag_digest"][:12] for s in steps]),
        ("each step's tag digest equals its source model's digest",
         all(s["tag_digest"] == s["source_digest"] for s in steps), [s["source_digest"][:12] for s in steps]),
        ("the temporary tag was removed", results["tag_removed"], results["tag_removed"]),
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    doc = {"environment": {"python": platform.python_version(), "platform": platform.platform(), "ollama": version,
                           "started": stamp},
           "results": results, "results_sha256": sha(canon(results)),
           "held": sum(ok for _, ok, _ in rows), "total": len(rows)}
    out = DEMO / "results" / "part-b-ollama.json"
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    for name, ok, observed in rows:
        print(f"{'held ' if ok else 'MISSED'}  {name}  ->  {observed}")
    print(f"{doc['held']}/{doc['total']} predictions held; written to {out.relative_to(DEMO)}")


if __name__ == "__main__":
    main()
