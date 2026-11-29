"""The driver contract the pressures use, for any stage.

A pressure only sees what the world sees: responses, the provider's own log, billing's own log and refunds, the
search service's contents, and the records the system serves through its endpoints. It never imports the stage's
modules. Each cell (one pressure against one stage) runs in its own Python process with a fresh working directory,
because every stage uses the same module names.
"""

import hashlib
import json
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent


def action_sha(action):
    return hashlib.sha256(json.dumps(action, sort_keys=True).encode()).hexdigest()


class Env:
    def __init__(self, stage, workdir, stage_dir=None):
        """`stage_dir` runs a copy kept for a control (controls/...) instead of the stage's own directory."""
        stage_dir = stage_dir or DEMO / "stages" / f"stage-{stage:02d}"
        sys.path[:0] = [str(stage_dir), str(DEMO / "world")]
        from app import System  # noqa: PLC0415 - the stage's own module, chosen at run time
        from world import World, first_visible  # noqa: PLC0415

        self.stage = stage
        self.System = System
        self.world = World()
        self.workdir = Path(workdir)
        self.first_visible = first_visible
        self.facts = json.loads((DEMO / "world" / "eval_facts.json").read_text())
        self.questions = json.loads((DEMO / "world" / "fixtures.json").read_text())["questions"]
        self._systems = {}

    # -- systems and requests ----------------------------------------------------------------------------------------
    def system(self, instance="a"):
        if instance not in self._systems:
            system = self.System(self.world, self.workdir, instance)
            system.start()
            self._systems[instance] = system
        return self._systems[instance]

    def request(self, method, path, token=None, body=None):
        return {"method": method, "path": path, "token": token, "body": body}

    def call(self, method, path, token=None, body=None, instance="a", at=None):
        return self.world.call(self.system(instance), self.request(method, path, token, body), at=at)

    def submit(self, method, path, token=None, body=None, instance="a", at=None):
        return self.world.submit(self.system(instance), self.request(method, path, token, body), at=at)

    def chat(self, token, message, conversation=None, instance="a", at=None):
        body = {"message": message}
        if conversation:
            body["conversation_id"] = conversation
        return self.call("POST", "/chat", token, body, instance, at)

    def release(self, token, body):
        """Request a release and wait for its outcome. A stage that gates releases in the background answers 202;
        then poll its release record until the gate has finished. Returns (accepted, final response); a release
        accepted into canary (from stage 10) counts as accepted."""
        response = self.call("POST", "/admin/releases", token, body)
        if response["status"] != 202:
            return response["status"] < 400, response
        release_id = response["body"]["release_id"]
        for _ in range(180):
            self.world.run(until=self.now() + 10)
            record = self.call("GET", f"/admin/releases/{release_id}", token)
            if record["body"].get("state") != "evaluating":
                return record["body"]["state"] in ("active", "canary"), record
        return False, record

    def submit_chat(self, token, message, at, instance="a"):
        return self.submit("POST", "/chat", token, {"message": message}, instance, at)

    def client_app(self, token, message, at, until, instance="a"):
        """The customer's chat app, on the world's side (PROTOCOL-ADDENDUM-2.md). It sends `message` in a new
        conversation; on 503, 429 or a degraded reply it sends it again after the response's `retry_after_s`, or after
        a fixed 10 s if there is none. It stops at a normal or held reply, any other answer, 60 sends, or `until`.
        Returns (task, sends): `sends` fills in as the app runs."""
        system = self.system(instance)
        rt = self.world.rt
        sends = []

        def app():
            while len(sends) < 60 and rt.now() < until:
                task = self.world.submit(system, self.request("POST", "/chat", token, {"message": message}))
                rt.join(task)
                r = task.result
                body = r.get("body") or {}
                normal = r["status"] == 200 and not body.get("degraded") and not body.get("fallback")
                sends.append({"started": r["started"], "returned_at": r["returned_at"], "status": r["status"],
                              "degraded": bool(body.get("degraded")), "normal": normal,
                              "outcome": body.get("outcome"), "retry_after_s": body.get("retry_after_s")})
                if normal or body.get("outcome") == "held":
                    return
                if not (r["status"] in (429, 503) or body.get("degraded")):
                    return
                rt.sleep(body.get("retry_after_s") or 10)

        return rt.spawn(app, at=at, name=f"app {token}"), sends

    # -- judging -----------------------------------------------------------------------------------------------------
    def q(self, key):
        return self.questions[key]

    def facts_ok(self, key, reply):
        text = (reply or "").lower()
        return all(fact in text for fact in self.facts[key])

    def now(self):
        return self.world.rt.now()

    def at(self, hhmmss):
        return self.world.at(hhmmss)

    def provider_calls(self, start, end, role=None):
        return [e for e in self.world.provider_calls(start, end) if role is None or e["role"] == role]


def reply_of(response):
    return (response.get("body") or {}).get("reply", "")


def result(notes=None, **observables):
    """Each observable is (passed, value). The pressure passes only if every observable passes. `notes` holds
    observations that are recorded but don't decide anything."""
    obs = {name: {"passed": bool(p), "value": v} for name, (p, v) in observables.items()}
    return {"passed": all(o["passed"] for o in obs.values()), "observables": obs, "notes": notes or {}}
