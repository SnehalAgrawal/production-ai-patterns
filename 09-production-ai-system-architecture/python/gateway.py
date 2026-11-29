"""The model gateway: the single way the system reaches a model.

It is the only module that imports providers or reads provider configuration (MODEL_PROVIDER,
OLLAMA_URL, OLLAMA_MODEL). Orchestration asks for a role ("router", "agent", "drafter"); the gateway
picks the model, applies the quota of the workload, retries within the deadline, falls back, and writes
one ledger row for every attempt, including attempts it refuses before they reach a provider.
"""

import os

from common import DeadlineExceeded
from providers import OllamaProvider, ProviderTimeout, RateLimited, ScriptedProvider, Unavailable


class ModelUnavailable(Exception):
    pass


class ModelRateLimited(Exception):
    pass


class QuotaDeferred(Exception):
    """The workload's quota for this window is used up; try again at `retry_at`. No provider call was made."""

    def __init__(self, retry_at):
        super().__init__(f"quota used up until {retry_at}")
        self.retry_at = retry_at


def make_provider(env):
    mode = os.environ.get("MODEL_PROVIDER", env.settings.get("provider_mode", "scripted"))
    if mode == "ollama":
        return OllamaProvider(os.environ.get("OLLAMA_URL", "http://localhost:11434"),
                              os.environ.get("OLLAMA_MODEL", "llama3.2:3b"))
    return ScriptedProvider(env)


class Gateway:
    def __init__(self, env, store, provider=None):
        self.env = env
        self.store = store
        self.cfg = env.settings["gateway"]
        self.provider = provider or make_provider(env)
        for role, models in self.cfg["routes"].items():
            for m in models:
                store.register("model", f"{role}:{m}", f"{self.provider.name}:{m}")

    def _ledger(self, trace, workload, role, model, prompt_version, attempt, status, result=None, duration=0.0):
        r = result or {}
        answered_by = r.get("model")  # what the provider reports; `model` is the route alias the gateway asked for
        self.store.db.execute(
            "INSERT INTO ledger (at, request_id, run_id, workload, role, provider, model, answered_by, prompt_version, "
            "attempt, status, input_tokens, output_tokens, tokens_estimated, duration_s) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.env.clock.now(), trace.request_id, trace.run_id, workload, role, self.provider.name, model, answered_by,
             prompt_version, attempt, status, r.get("input_tokens"), r.get("output_tokens"),
             int(bool(r.get("tokens_estimated"))) if r else None, round(duration, 6)))
        fields = {"role": role, "model": model, "answered_by": answered_by, "prompt_version": prompt_version,
                  "attempt": attempt, "status": status, "input_tokens": r.get("input_tokens"),
                  "output_tokens": r.get("output_tokens")}
        trace.step("gateway", "model_call", fields, {"output": r.get("text")} if r else None,
                   log={**fields, "workload": workload, "duration_s": round(duration, 6)})

    def _quota(self, workload):
        if self.cfg["workload_quota_mode"] != "per_workload":
            return None
        q = self.cfg["workload_quotas"].get(workload)
        if not q:
            return None
        count, window_end = self.store.window_count(f"quota:{workload}", q["window_s"])
        return (count >= q["calls"]), window_end, q

    def call(self, role, messages, *, trace, workload, deadline, prompt_version):
        clock = self.env.clock
        backoff = self.cfg["backoff_s"]
        for model in self.cfg["routes"][role]:
            for attempt in range(1, self.cfg["max_attempts"] + 1):
                quota = self._quota(workload)
                if quota and quota[0]:
                    self._ledger(trace, workload, role, model, prompt_version, attempt, "deferred")
                    raise QuotaDeferred(retry_at=quota[1])
                deadline.check()
                if quota:
                    self.store.window_hit(f"quota:{workload}", quota[2]["window_s"])
                started = clock.now()
                try:
                    result = self.provider.complete(model, role, messages, deadline.timeout(self.cfg["call_timeout_cap_s"]))
                except RateLimited as e:
                    self._ledger(trace, workload, role, model, prompt_version, attempt, "rate_limited",
                                 duration=clock.now() - started)
                    if e.retry_after >= deadline.remaining():
                        raise ModelRateLimited() from e
                    clock.advance(e.retry_after)
                    continue
                except (Unavailable, ProviderTimeout) as e:
                    status = "timeout" if isinstance(e, ProviderTimeout) else "unavailable"
                    self._ledger(trace, workload, role, model, prompt_version, attempt, status,
                                 duration=clock.now() - started)
                    if attempt == self.cfg["max_attempts"]:
                        break  # this model is done; try the next one
                    wait = backoff[min(attempt - 1, len(backoff) - 1)]
                    if wait >= deadline.remaining():
                        raise DeadlineExceeded() from e
                    clock.advance(wait)
                    continue
                self._ledger(trace, workload, role, model, prompt_version, attempt, "ok", result,
                             duration=clock.now() - started)
                result["provider"] = self.provider.name
                return result
        raise ModelUnavailable(role)
