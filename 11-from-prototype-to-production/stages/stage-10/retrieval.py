"""Retrieval: building the index from the help center, and querying it.

The help center is cut into sections at its second-level headings. Each section's id is the document name plus the
heading as a slug (billing-guide#failed-payments). The index version is the SHA-256 of the sections' ids and texts,
so any change to what can be retrieved changes the version.

Since stage 9, each tenant has its own index (`helpcenter:<tenant>`), built from its own help center, and every query
names the tenant from the request. There is no shared index to fall back to: a query without a tenant finds no index
and returns nothing, and one tenant's documents can't change another tenant's results (Article #50 measured an index
per tenant as the only retrieval design without that interference). The score threshold is a per-tenant knob.
"""

import hashlib
import json
import re


def index(tenant):
    if not tenant:
        raise ValueError("no tenant: refusing to query")
    return f"helpcenter:{tenant}"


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
    def __init__(self, world, settings, tenants):
        self.world = world
        self.settings = settings["retrieval"]
        self.tenants = tenants

    def build_if_needed(self):
        for tenant, helpcenter in self.world.helpcenters.items():
            if self.world.search.exists(index(tenant)):
                continue
            sections = []
            for name, text in helpcenter.documents():
                sections.extend(sections_of(name, text))
            self.world.search.put(index(tenant), sections)

    def index_exists(self, tenant):
        return self.world.search.exists(index(tenant))

    def version(self, tenant):
        rows = sorted((s["id"], hashlib.sha256(s["text"].encode()).hexdigest())
                      for s in self.world.search.sections(index(tenant)))
        return "idx-" + hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:12]

    def query(self, text, tenant, timeout=None):
        return self.world.search.query(index(tenant), text, k=self.settings["k"],
                                       min_score=self.tenants[tenant]["retrieval_min_score"], timeout=timeout)

    def upsert_article(self, article, tags, tenant):
        """Since stage 8: an imported article replaces any earlier copy with the same id, so a second delivery of the
        same message leaves one copy."""
        self.world.search.upsert(index(tenant), {"id": f"kb#{article['id']}",
                                         "text": f"{article['title']}\n{article['text']}\nTags: {', '.join(tags)}"})
