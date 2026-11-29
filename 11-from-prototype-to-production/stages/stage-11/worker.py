"""The worker: a separate deployable that runs the background path. Here its slots run as tasks next to the web
handlers, standing in for a second process.

Each slot leases one message at a time, tags the article with one model call in the bulk lane (which waits for its
share of the provider's limit instead of calling into a 429), puts the article in the index by id, and completes the
message with its lease token. A failure goes back to the queue with a backoff. Since stage 9, it acts for the tenant
the message carries: that tenant's index, that tenant's tags on the ledger.
"""

import json

import llm


class Worker:
    def __init__(self, system, name):
        self.system = system
        self.name = name
        self.settings = system.settings["jobs"]

    def start(self):
        rt = self.system.world.rt
        for slot in range(self.settings["worker_slots"]):
            rt.spawn(self.loop, f"{self.name}-{slot}", name=f"worker {self.name}-{slot}")

    def loop(self, slot):
        """An idle slot polls less and less often (1 s, doubling up to `poll_max_s`), and again every second once it
        finds work."""
        rt = self.system.world.rt
        idle = self.settings["poll_s"]
        while True:
            message = self.system.queue.lease(slot)
            if message is None:
                rt.sleep(idle)
                idle = min(idle * 2, self.settings["poll_max_s"])
                continue
            idle = self.settings["poll_s"]
            self.process(message)

    def process(self, message):
        system = self.system
        article = message["payload"]
        release = system.active_release()
        version = release["manifest"]["prompts"]["tagger"]
        messages = [{"role": "system", "content": system.prompts[f"tagger/{version}"]},
                    {"role": "user", "content": f"Article {article['id']}: {article['title']}\n{article['text']}"}]
        try:
            result = llm.chat(system.world, system.settings, model=release["manifest"]["models"]["tagger"],
                              messages=messages, timeout=self.settings["bulk_call_timeout_s"],
                              tags={"tenant": message["tenant"], "release_id": release["id"], "feature": "import",
                                    "step": "tagger",
                                    "workload": "bulk",
                                    "prompt_version": f"tagger/{version}", "request_id": message["id"]},
                              ledger=system.store.write_ledger, admission=system.store)
            tags = json.loads(result["content"]).get("tags", [])
        except (llm.LLMError, ValueError) as error:
            system.queue.fail(message, getattr(error, "code", type(error).__name__))
            return
        system.retrieval.upsert_article(article, tags, message["tenant"])
        system.queue.complete(message)
