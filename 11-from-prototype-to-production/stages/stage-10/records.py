"""The trace: one record per chat request that can explain the reply, not just find it.

It holds a span for each step (with its start and end on the clock), the index version, the ids of the sections
retrieval returned, every prompt version and model the run used, and the question and reply as references to stored content, which
has its own retention. It is written to the shared store.
"""

import hashlib


class Trace:
    def __init__(self, store, request_id, user):
        self.store = store
        self.row = {"request_id": request_id, "tenant": user["tenant"], "release_id": None, "at": store.now(), "conversation_id": None, "user": user["user"],
                    "customer": user["customer"], "prompt_version": None, "model": None, "index_version": None,
                    "retrieved": [], "spans": [], "question_ref": None, "reply_ref": None, "question_sha": None,
                    "outcome": None, "tokens_in": 0, "tokens_out": 0}
        self._open = None

    def span(self, name, **attributes):
        self.end_span()
        self._open = {"name": name, "start": round(self.store.now(), 3), **attributes}
        return self

    def end_span(self, **attributes):
        if self._open is not None:
            self._open.update(attributes, end=round(self.store.now(), 3))
            self.row["spans"].append(self._open)
            self._open = None

    def set(self, **fields):
        self.row.update(fields)

    def used(self, prompt, model):
        """A run can make several model calls: record every prompt version and model it used, in order."""
        for field, value in (("prompt_version", prompt), ("model", model)):
            names = self.row[field].split(" ") if self.row[field] else []
            if value not in names:
                self.row[field] = " ".join(names + [value])

    def add_tokens(self, tokens_in, tokens_out):
        self.row["tokens_in"] += tokens_in
        self.row["tokens_out"] += tokens_out

    def question(self, text):
        self.row["question_sha"] = hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()

    def finish(self, outcome):
        self.end_span()
        self.row["outcome"] = outcome
        self.store.write_trace(self.row)
