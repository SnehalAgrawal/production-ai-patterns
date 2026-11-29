"""Retrieval: a versioned index built from the help-center documents, and a query path.

The index is a build artifact: the documents are the source of truth, and the index is named by the
SHA-256 of its sections, so every result can say which version answered. Scoring is a small BM25 over
words: retrieval quality is not this demo's subject (Articles #12-#17 measured it); its boundary is.
"""

import hashlib
import json
import math
import re
from collections import Counter

from common import DATA

STOPWORDS = set("""a an and are as at be by can do does for from how i in is it its my of on or our so that the
this to was we what when where which who why will with you your me us after before many much long""".split())


class RetrievalUnavailable(Exception):
    pass


class RetrievalTimeout(Exception):
    pass


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def stem(word):
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("ied") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def terms(text):
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS]


def sections(paths):
    """Split Markdown documents into sections at every heading. Id: <file stem>#<heading slug>."""
    out = []
    for path in paths:
        current = None
        for line in path.read_text().splitlines():
            m = re.match(r"^(#{1,3})\s+(.*)$", line)
            if m:
                current = {"id": f"{path.stem}#{slug(m.group(2))}", "heading": m.group(2), "lines": [m.group(2)]}
                out.append(current)
            elif current is not None:
                current["lines"].append(line)
    return [{"id": s["id"], "heading": s["heading"], "text": "\n".join(s["lines"]).strip()} for s in out]


def build(documents):
    """Build the index from document paths. Returns the index (a dict) and its version."""
    secs = sections(documents)
    version = "idx-" + hashlib.sha256(json.dumps([[s["id"], s["text"]] for s in secs]).encode()).hexdigest()[:12]
    df = Counter()
    for s in secs:
        df.update(set(terms(s["text"])))
    return {"version": version, "sections": secs, "df": dict(df), "n": len(secs),
            "avg_len": sum(len(terms(s["text"])) for s in secs) / len(secs)}, version


def document_paths(env):
    paths = sorted((DATA / "documents").glob("*.md"))
    paths += [DATA / p for p in env.settings.get("extra_documents", [])]
    return paths


class Retrieval:
    def __init__(self, env, store):
        self.env = env
        index, version = build(document_paths(env))
        path = env.dir / f"index-{version}.json"
        if not path.exists():
            path.write_text(json.dumps(index, sort_keys=True))
        self.index = index
        self.version = version
        store.register("index", version, version)
        store.set_active("index", version)

    @staticmethod
    def load(env, version):
        """A retained index version, to rebuild what a past run retrieved (F2)."""
        return json.loads((env.dir / f"index-{version}.json").read_text())

    def search(self, question, k):
        idx = self.index
        q = terms(question)
        scored = []
        for s in idx["sections"]:
            words = terms(s["text"])
            tf = Counter(words)
            score = 0.0
            for t in set(q):
                if t not in tf:
                    continue
                idf = math.log(1 + (idx["n"] - idx["df"][t] + 0.5) / (idx["df"][t] + 0.5))
                f = tf[t]
                score += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(words) / idx["avg_len"]))
            scored.append((round(score, 6), s["id"], s))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [{"id": sid, "score": score, "text": s["text"],
                 "text_sha256_12": hashlib.sha256(s["text"].encode()).hexdigest()[:12]}
                for score, sid, s in scored[:k]]

    def query(self, question, deadline):
        """The query path, with the configured fault and latency. Returns passages above the threshold."""
        cfg = self.env.settings["retrieval"]
        if cfg.get("fault") == "unavailable":
            self.env.clock.advance(0.1)
            raise RetrievalUnavailable()
        timeout = deadline.timeout(self.env.settings["gateway"]["call_timeout_cap_s"])
        if cfg["latency_s"] > timeout:
            self.env.clock.advance(max(timeout, 0))
            raise RetrievalTimeout()
        self.env.clock.advance(cfg["latency_s"])
        hits = self.search(question, cfg["k"])
        return [h for h in hits if h["score"] >= cfg["min_score"]]
