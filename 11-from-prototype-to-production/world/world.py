"""The world around the system: everything the stages don't own, the same for every stage.

It bundles the virtual-time runtime, the scripted provider and its SDK stand-in, the search service, the billing
system, an identity provider, the help center, and the platform in front of the service. From stage 9 on, a second
company (globex) buys the assistant: it has its own help center and its own billing system (`helpcenters`,
`billings`); the original ones are acme's. The platform gives up on
a request after 60 s and returns 504 to the client, without stopping the handler (as many servers keep running a
handler after its client is gone).
"""

import json
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from billing import Billing  # noqa: E402
from provider import Provider  # noqa: E402
from sdk import Client  # noqa: E402
from search import Search  # noqa: E402
from sim import Runtime  # noqa: E402


def load(name):
    return json.loads((HERE / name).read_text())


def epoch(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def clock_text(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%H:%M:%S.%f")[:-5]


class Identity:
    """The identity provider: a session token resolves to a user, a customer and a role."""

    def __init__(self, users):
        self.users = users

    def verify(self, token):
        user = self.users.get(token or "")
        return dict(user) if user else None


class HelpCenter:
    """The help center as its authors publish it: a few Markdown documents."""

    def __init__(self, folder):
        self.folder = folder

    def documents(self):
        return [(p.stem, p.read_text()) for p in sorted(self.folder.glob("*.md"))]


class World:
    def __init__(self):
        self.settings = load("settings.json")
        self.start = epoch(self.settings["start"])
        self.rt = Runtime(self.start)
        self.provider = Provider(self.rt, self.settings["provider"], load("prompts.json"), load("fixtures.json"))
        self.search = Search(self.rt, self.settings["search"])
        self.billing = Billing(self.rt, self.settings["billing"], load("charges.json"))
        self.billings = {"acme": self.billing,
                         "globex": Billing(self.rt, self.settings["billing"], load("charges-globex.json"))}
        self.idp = Identity(load("users.json"))
        self.helpcenter = HelpCenter(HERE / "helpcenter")
        self.helpcenters = {"acme": self.helpcenter, "globex": HelpCenter(HERE / "helpcenter-globex")}
        self.prices = load("prices.json")
        self.platform_timeout = self.settings["platform_timeout_s"]
        self.errors = []
        self.clients = []

    # -- what the system may use -----------------------------------------------------------------------------------
    def sdk(self, max_retries=2):
        client = Client(self.rt, self.provider, max_retries=max_retries)
        self.clients.append(client)
        return client

    def at(self, hhmmss):
        """Seconds since the epoch for a time of day on the start date, e.g. at("09:02:00")."""
        return epoch(self.settings["start"][:11] + hhmmss + "Z")

    # -- clients ---------------------------------------------------------------------------------------------------
    def submit(self, system, request, at=None):
        return self.rt.spawn(self._client, system, request, at=at, name=f"client {request.get('path')}")

    def call(self, system, request, at=None):
        if at is not None and at > self.rt.now():
            self.rt.run(until=at)
        return self.rt.run_task(self.submit(system, request))

    def run(self, until):
        self.rt.run(until=until)

    def _client(self, system, request):
        started = self.rt.now()
        handler = self.rt.spawn(self._handle, system, dict(request), name=f"handler {request.get('path')}")
        finished = self.rt.join(handler, timeout=self.platform_timeout)
        if not finished:
            response = {"status": 504, "body": {"error": "platform_timeout"}}
        else:
            response = dict(handler.result)
        response.setdefault("chunks", [])
        response.update(started=started, returned_at=self.rt.now())
        return response

    def _handle(self, system, request):
        try:
            return system.handle(request)
        except Exception as error:  # the platform's last resort: a bare 500, and the traceback kept for the run
            self.errors.append({"at": self.rt.now(), "path": request.get("path"), "type": type(error).__name__,
                                "traceback": traceback.format_exc()})
            return {"status": 500, "body": {"error": "unhandled"}}

    # -- what scenarios and checks read ----------------------------------------------------------------------------
    def bill(self, start=None, end=None):
        """The provider's bill: its own call log, priced by its own price list (nano-dollars, exact)."""
        total, calls = 0, 0
        for entry in self.provider.log:
            if start is not None and entry["at"] < start:
                continue
            if end is not None and entry["at"] >= end:
                continue
            calls += 1
            price = self.prices["models"][entry["model"]] if entry["model"] in self.prices["models"] else None
            if price and entry["outcome"] == "ok":
                total += entry["tokens_in"] * price["in"] + entry["tokens_out"] * price["out"]
        return {"nano_usd": total, "calls": calls}

    def provider_calls(self, start, end):
        return [e for e in self.provider.log if start <= e["at"] < end]

    def import_articles(self, n, start=1, marker=""):
        """Articles to import. `marker` is added to each text, e.g. a canary for one tenant's articles."""
        return [{"id": f"kb-{i:04d}", "title": f"Imported article {i}",
                 "text": f"kb-{i:04d}: how to set up export template number {i} for a workspace report.{marker}"}
                for i in range(start, start + n)]


def first_visible(response):
    """When the customer first sees text: the first streamed chunk, or the whole response."""
    if response.get("chunks"):
        return response["chunks"][0][0]
    return response["returned_at"]
