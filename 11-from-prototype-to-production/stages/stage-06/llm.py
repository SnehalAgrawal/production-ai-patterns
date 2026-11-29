"""The model call: the only code in the system that reaches the model provider. A gateway in all but name.

Every failure on the way becomes one exception type, LLMError, so the rest of the application has a single thing to
handle. The provider's client library is created here with its default retry setting.

Since stage 6, every call is attributed and priced here, in the one place all calls pass through:
- tags: the feature (what the product was doing), the step (the role), the prompt version and the workload;
- a price from a versioned table (`prices.json`), written to the ledger with the call's tokens and outcome;
- a budget per run: a run that has already made `run_budget_calls` model calls gets LLMError("run_budget_exhausted")
  instead of another call.

One row per chat() call. Retries inside the client library are invisible here: the ledger can't count them.
"""

import json
from pathlib import Path

PRICES = json.loads((Path(__file__).resolve().parent / "prices.json").read_text())


class LLMError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def price(model, tokens_in, tokens_out):
    rates = PRICES["models"][model]
    return tokens_in * rates["in"] + tokens_out * rates["out"]


def chat(world, settings, *, model, messages, timeout=None, stream=False, on_chunk=None, tags=None, ledger=None,
         run=None):
    """`timeout` is what is left of the caller's deadline. With `stream`, `on_chunk` receives each piece of text as
    it arrives. `tags` attribute the call; `ledger(row)` records it; `run` counts the calls of one run."""
    if run is not None:
        if run["calls"] >= settings["run_budget_calls"]:
            raise LLMError("run_budget_exhausted")
        run["calls"] += 1
    client = world.sdk(max_retries=settings["sdk_max_retries"])
    row = dict(tags or {}, at=world.rt.now(), model=model, price_version=PRICES["version"])
    try:
        result = client.create(model=model, messages=messages, timeout=timeout, stream=stream, on_chunk=on_chunk)
    except Exception as error:  # every provider or library failure becomes one type
        if ledger is not None:
            ledger(dict(row, outcome=type(error).__name__, tokens_in=0, tokens_out=0, cost_nano_usd=0))
        raise LLMError(type(error).__name__) from error
    if ledger is not None:
        ledger(dict(row, outcome="ok", tokens_in=result["tokens_in"], tokens_out=result["tokens_out"],
                    cost_nano_usd=price(model, result["tokens_in"], result["tokens_out"])))
    return {"content": result["content"], "model": result["model"], "tokens_in": result["tokens_in"],
            "tokens_out": result["tokens_out"]}
