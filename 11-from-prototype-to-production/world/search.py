"""A stand-in search service: named indexes of sections, queried with BM25.

The system decides what goes in (and how sections are cut and named); the service stores and ranks them. `add`
appends a section even if one with the same id is already there, as an append-only index would; `upsert` replaces
it. Each query waits on the virtual clock.
"""

import math
import re
from collections import Counter

WORD = re.compile(r"[a-z0-9]+")


def tokens(text):
    return WORD.findall(text.lower())


class SearchTimeout(Exception):
    pass


class Search:
    def __init__(self, rt, settings):
        self.rt = rt
        self.latency = settings["latency_s"]
        self.indexes = {}
        self.slow_once = None
        self.queries = 0

    def exists(self, name):
        return name in self.indexes

    def put(self, name, sections):
        self.indexes[name] = [dict(s) for s in sections]

    def add(self, name, section):
        self.indexes.setdefault(name, []).append(dict(section))

    def upsert(self, name, section):
        rows = self.indexes.setdefault(name, [])
        for i, row in enumerate(rows):
            if row["id"] == section["id"]:
                rows[i] = dict(section)
                return
        rows.append(dict(section))

    def sections(self, name):
        return [dict(s) for s in self.indexes.get(name, [])]

    def query(self, name, text, k=3, min_score=0.0, timeout=None):
        latency = self.latency
        if self.slow_once is not None:
            latency, self.slow_once = self.slow_once, None
        if timeout is not None and latency > timeout:
            self.rt.sleep(timeout)
            raise SearchTimeout("search timed out")
        self.rt.sleep(latency)
        self.queries += 1
        return self._rank(self.indexes.get(name, []), text, k, min_score)

    @staticmethod
    def _rank(rows, text, k, min_score, k1=1.5, b=0.75):
        docs = [tokens(r["text"]) for r in rows]
        if not docs:
            return []
        avg = sum(len(d) for d in docs) / len(docs)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        scored = []
        for row, doc in zip(rows, docs):
            tf = Counter(doc)
            score = 0.0
            for term in set(tokens(text)):
                if term not in tf:
                    continue
                idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * len(doc) / avg))
            if score >= min_score:
                scored.append((round(score, 6), row))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
        return [dict(row, score=score) for score, row in scored[:k]]
