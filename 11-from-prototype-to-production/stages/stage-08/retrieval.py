"""Retrieval: building the index from the help center, and querying it.

The help center is cut into sections at its second-level headings. Each section's id is the document name plus the
heading as a slug (billing-guide#failed-payments). The index version is the SHA-256 of the sections' ids and texts,
so any change to what can be retrieved changes the version.
"""

import hashlib
import json
import re

INDEX = "helpcenter"


def slug(heading):
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def sections_of(name, text):
    sections, heading, lines = [], None, []
    for line in text.splitlines():
        if line.startswith("## "):
            if heading is not None:
                sections.append({"id": f"{name}#{slug(heading)}", "text": "\n".join(lines).strip()})
            heading, lines = line[3:].strip(), [line]
        elif heading is not None:
            lines.append(line)
    if heading is not None:
        sections.append({"id": f"{name}#{slug(heading)}", "text": "\n".join(lines).strip()})
    return sections


class Retrieval:
    def __init__(self, world, settings):
        self.world = world
        self.settings = settings["retrieval"]

    def build_if_needed(self):
        if self.world.search.exists(INDEX):
            return
        sections = []
        for name, text in self.world.helpcenter.documents():
            sections.extend(sections_of(name, text))
        self.world.search.put(INDEX, sections)

    def version(self):
        rows = sorted((s["id"], hashlib.sha256(s["text"].encode()).hexdigest()) for s in self.world.search.sections(INDEX))
        return "idx-" + hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:12]

    def query(self, text, timeout=None):
        return self.world.search.query(INDEX, text, k=self.settings["k"], min_score=self.settings["min_score"],
                                       timeout=timeout)

    def upsert_article(self, article, tags):
        """Since stage 8: an imported article replaces any earlier copy with the same id, so a second delivery of the
        same message leaves one copy."""
        self.world.search.upsert(INDEX, {"id": f"kb#{article['id']}",
                                         "text": f"{article['title']}\n{article['text']}\nTags: {', '.join(tags)}"})
