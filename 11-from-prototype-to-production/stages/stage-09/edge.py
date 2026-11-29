"""The front door: who is asking, whether they may, and whether the request is acceptable at all.

- Identity comes from the identity provider, by the session token. A customer id in the body is never trusted.
- Roles: customers chat; reviewers decide approvals; operators use the admin endpoints.
- A per-user limit on chat requests, counted in the shared store, so every instance sees the same count.
- The size checks the prototype had, now before anything else runs.
- A kill switch: when it is on, chat returns a fixed message and the contact form, and no model is called.
- Every request leaves a request record: endpoint, user, status, elapsed time.
- Since stage 9, the tenant comes from the identity too, and is part of every user's key: user ids are unique only
  within a tenant (u_42 exists at acme and at globex).
- Admission after an outage (PROTOCOL-ADDENDUM-2.md): while the provider's pause holds, or beyond the ramp's turns
  for this second, a chat turn is not admitted to the model path. It is answered in the degraded mode instead, and
  the app is told when to come back, with jitter, so that the customers who waited don't all return at once.
"""

FIXED = {"empty_message": 400, "message_too_long": 400}


class Edge:
    def __init__(self, world, store, settings, instance):
        self.world = world
        self.store = store
        self.settings = settings
        self.instance = instance

    def authenticate(self, token):
        return self.world.idp.verify(token)

    def authorize(self, user, method, path):
        if path.startswith("/admin/"):
            return user["role"] == "operator"
        if path.startswith("/approvals"):
            return user["role"] == "reviewer"
        if (method, path) == ("POST", "/chat"):
            return user["role"] == "customer"
        return True

    def admit_chat(self, user, body):
        """Returns None if the chat request may go ahead, or the response to send instead."""
        message = body.get("message")
        if not isinstance(message, str) or not message.strip():
            return {"status": 400, "body": {"error": "empty_message"}}
        if len(message) > self.settings["max_message_chars"]:
            return {"status": 400, "body": {"error": "message_too_long"}}
        limit = self.settings["user_limit"]
        count, reset = self.store.count_request(f"{user['tenant']}:{user['user']}", limit["window_s"])
        if count > limit["requests"]:
            return {"status": 429, "body": {"error": "rate_limited", "retry_after_s": round(reset - self.store.now(), 1)}}
        if self.store.flag("kill_switch") == "on":
            return {"status": 200, "body": {"reply": self.settings["fallback_reply"], "fallback": True,
                                            "contact_form": self.settings["contact_form"]}}
        return None

    def admit_model(self, user):
        """Whether this chat turn may use the model: False while the provider's pause holds, while the user's tenant
        has used up its interactive share (since stage 9), or when the ramp's turns for this second are used up.
        Counted in the shared store, for every instance together."""
        admitted, _ = self.store.admit_turn(self.settings["recovery"]["ramp"], user["tenant"])
        return admitted

    def retry_after(self, jitter, user):
        """What a degraded reply tells the app: the time left of the pause, or the base wait, plus jitter."""
        recovery = self.settings["recovery"]
        base = self.store.pause_left(user["tenant"]) or recovery["retry_base_s"]
        return round(base + jitter.uniform(0, recovery["jitter_s"]), 1)

    def record(self, request_id, request, user, response, started):
        endpoint = request["path"].split("?", 1)[0]
        self.store.write_request({"id": request_id, "tenant": user["tenant"] if user else None, "at": started, "instance": self.instance,
                                  "method": request["method"], "endpoint": endpoint,
                                  "user": user["user"] if user else None, "status": response["status"],
                                  "elapsed": round(self.store.now() - started, 3)})
