"""The model call: the only code in the system that reaches the model provider. A gateway in all but name.

Every failure on the way becomes one exception type, LLMError, so the rest of the application has a single thing to
handle.

Since stage 6, every call is attributed and priced here, in the one place all calls pass through:
- tags: the feature (what the product was doing), the step (the role), the prompt version and the workload;
- a price from a versioned table (`prices.json`), written to the ledger with the call's tokens and outcome;
- a budget per run: a run that has already made `run_budget_calls` model calls gets LLMError("run_budget_exhausted")
  instead of another call.

Since stage 7, this is the only place that retries provider errors:
- the client library's own retries are switched off (max_retries=0), and no caller retries;
- at most `max_attempts` attempts per call, on "overloaded" and rate-limit errors, inside the caller's timeout (what
  is left of its deadline); a rate limit is retried only if its reset comes before the timeout;
- a circuit breaker per process: after `failures` consecutive "overloaded" answers it opens for `open_s` seconds,
  and calls fail at once without reaching the provider; then one probe is let through, which closes it or opens it
  again;
- every attempt that reaches the provider is a ledger row.

Since the recovery wave (PROTOCOL-ADDENDUM-2.md), the provider's Retry-After holds for every instance: a rate-limit
error pauses all model calls until its window resets (they fail at once, without reaching the provider), and it
halves the ramp the edge admits chat turns at. A breaker that closes after being open starts that ramp. The shared
state is `admission` (the store). Since stage 9, a tenant's interactive share refusing a call pauses that tenant's
chat turns (only that tenant's) until the share reopens: the share is a limit too, and without the pause the first
calls of new turns took every slot and no turn finished (deviation D5 in the README).

Since stage 8, bulk work has its own lane: calls with workload "bulk" may use `calls_per_window` of each window of
the provider's limit (per process). A bulk call over its share waits for the next window inside the gateway, with no
provider call, instead of calling into a 429. Interactive calls keep the rest of the limit.

Since stage 10, a model the price table doesn't cover is refused before any call (the release gate refuses such a
manifest first): a new snapshot means a new row in the price table, kept current by whoever owns it.

Since stage 9, every call is tagged with its tenant, and each tenant's interactive calls may use at most
`calls_per_window` of each window (per process): one tenant's burst waits, or fails within its deadline, instead of
taking the whole provider limit from the others. These caps limit; they don't reserve. With the bulk lane in use as
well, the caps and the lane together add up to more than the provider allows (Article #50: a cap reserves nothing).
"""

import json
from pathlib import Path

PRICES = json.loads((Path(__file__).resolve().parent / "prices.json").read_text())
BREAKERS = {}
LANES = {}
TENANT_WINDOWS = {}


class LLMError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def priced(model):
    return model in PRICES["models"]


def price(model, tokens_in, tokens_out):
    rates = PRICES["models"][model]
    return tokens_in * rates["in"] + tokens_out * rates["out"]


class Breaker:
    def __init__(self, failures, open_s):
        self.limit, self.open_s = failures, open_s
        self.failures, self.open_until, self.probing = 0, None, False

    def admit(self, now):
        """Returns "closed", "probe", or None (open: don't call)."""
        if self.open_until is None:
            return "closed"
        if now < self.open_until or self.probing:
            return None
        self.probing = True
        return "probe"

    def record(self, now, overloaded):
        """Returns True when a success closes a breaker that was open: the provider has recovered."""
        self.probing = False
        if not overloaded:
            recovered = self.open_until is not None
            self.failures, self.open_until = 0, None
            return recovered
        self.failures += 1
        if self.open_until is not None or self.failures >= self.limit:
            self.open_until = now + self.open_s
        return False


def wait_for_bulk_share(world, lane, ends):
    """Take one bulk slot in the current window, waiting for the next window if the share is used up."""
    rt = world.rt
    counts = LANES.setdefault(id(world), {})
    while True:
        window = int(rt.now() // lane["window_s"]) * lane["window_s"]
        if counts.get(window, 0) < lane["calls_per_window"]:
            counts[window] = counts.get(window, 0) + 1
            return
        reopen = window + lane["window_s"]
        if ends is not None and reopen >= ends:
            raise LLMError("bulk_share_wait_exceeded")
        rt.sleep(reopen - rt.now())


def wait_for_tenant_share(world, tenant, share, ends):
    """Take one interactive slot of this tenant's share in the current window, waiting for the next if it's used up."""
    rt = world.rt
    counts = TENANT_WINDOWS.setdefault((id(world), tenant), {})
    while True:
        window = int(rt.now() // share["window_s"]) * share["window_s"]
        if counts.get(window, 0) < share["calls_per_window"]:
            counts[window] = counts.get(window, 0) + 1
            return
        reopen = window + share["window_s"]
        if ends is not None and reopen >= ends:
            raise LLMError("tenant_share_exceeded")
        rt.sleep(reopen - rt.now())


def chat(world, settings, *, model, messages, timeout=None, stream=False, on_chunk=None, tags=None, ledger=None,
         run=None, admission=None):
    """`timeout` is what is left of the caller's deadline. With `stream`, `on_chunk` receives each piece of text as
    it arrives. `tags` attribute the call; `ledger(row)` records each attempt; `run` counts the calls of one run;
    `admission` is the state shared by every instance: the provider's pause and the ramp after an outage."""
    if not priced(model):  # since stage 10: a call the ledger couldn't price is refused, not made
        raise LLMError("unpriced_model")
    if run is not None:
        if run["calls"] >= settings["run_budget_calls"]:
            raise LLMError("run_budget_exhausted")
        run["calls"] += 1
    gateway = settings["gateway"]
    breaker = BREAKERS.setdefault(id(world), Breaker(gateway["breaker"]["failures"], gateway["breaker"]["open_s"]))
    client = world.sdk(max_retries=settings["sdk_max_retries"])
    rt = world.rt
    ends = None if timeout is None else rt.now() + timeout
    attempt = 0
    ramp = settings["recovery"]["ramp"]
    while True:
        if admission is not None and admission.pause_left() > 0:
            raise LLMError("provider_paused")
        if (tags or {}).get("workload") == "bulk":
            wait_for_bulk_share(world, gateway["lanes"]["bulk"], ends)
        elif (tags or {}).get("workload") == "chat":
            share = gateway["tenant_interactive"]
            try:
                wait_for_tenant_share(world, (tags or {}).get("tenant"), share, ends)
            except LLMError:  # the share's own refusal pauses this tenant's chat turns until it reopens (D5)
                if admission is not None:
                    admission.tenant_paused((tags or {}).get("tenant"),
                                            (rt.now() // share["window_s"] + 1) * share["window_s"])
                raise
        state = breaker.admit(rt.now())
        if state is None:
            raise LLMError("circuit_open")
        attempt += 1
        row = dict(tags or {}, at=rt.now(), model=model, price_version=PRICES["version"])
        left = None if ends is None else ends - rt.now()
        try:
            result = client.create(model=model, messages=messages, timeout=left, stream=stream, on_chunk=on_chunk)
        except Exception as error:  # every provider or library failure becomes one type
            name = type(error).__name__
            if name == "Overloaded":
                breaker.record(rt.now(), overloaded=True)
            else:  # a rate limit or a timeout says nothing about whether the provider is down
                breaker.probing = False
            if ledger is not None:
                ledger(dict(row, outcome=name, tokens_in=0, tokens_out=0, cost_nano_usd=0))
            wait = gateway["backoff_s"]
            if name == "RateLimited":
                wait = max(wait, error.retry_after)
                if admission is not None:  # the provider's Retry-After counts from when the call reached it
                    admission.rate_limited(row["at"] + error.retry_after, ramp)
            retryable = name in ("Overloaded", "RateLimited") and state == "closed"
            if not retryable or attempt >= gateway["max_attempts"] or (ends is not None and rt.now() + wait >= ends):
                raise LLMError(name) from error
            rt.sleep(wait)
            continue
        if breaker.record(rt.now(), overloaded=False) and admission is not None:
            admission.recovered(ramp)
        if ledger is not None:
            ledger(dict(row, outcome="ok", tokens_in=result["tokens_in"], tokens_out=result["tokens_out"],
                        cost_nano_usd=price(model, result["tokens_in"], result["tokens_out"])))
        return {"content": result["content"], "model": result["model"], "tokens_in": result["tokens_in"],
                "tokens_out": result["tokens_out"], "attempts": attempt}
