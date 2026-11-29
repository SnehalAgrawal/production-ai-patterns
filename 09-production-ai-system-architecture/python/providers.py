"""Model providers. Only gateway.py may import this module (test_architecture.py checks it).

ScriptedProvider is a stand-in: no model is run. For each question (the first user message, or its
"Question:" line), data/fixtures.json lists raw outputs per role, returned in call order; the last one
repeats. The stand-in also enforces its own limit of calls per fixed window across every caller, and
keeps its own log of every call it receives, separate from the gateway's ledger.

OllamaProvider calls a local Ollama server (Part B, optional).
"""

import http.client
import json
import math
import time
import urllib.error
import urllib.request

from common import load_json, window_start


class ProviderError(Exception):
    pass


class Unavailable(ProviderError):
    pass


class ProviderTimeout(ProviderError):
    pass


class RateLimited(ProviderError):
    def __init__(self, retry_after):
        super().__init__(f"rate limited; retry after {retry_after:.1f} s")
        self.retry_after = retry_after


def estimate_tokens(text):
    """A rough estimate (characters / 4). The scripted stand-in has no tokenizer."""
    return math.ceil(len(text) / 4)


def question_of(messages):
    """The current question: the last user message that starts with "Question: " (its first line)."""
    for m in reversed(messages):
        if m["role"] == "user" and m["content"].startswith("Question: "):
            return m["content"].splitlines()[0][len("Question: "):]
    return ""


class ScriptedProvider:
    name = "scripted"

    def __init__(self, env):
        self.env = env
        fx = load_json("fixtures.json")
        self.scripts = dict(fx["scripts"])
        self.scripts.update(fx["scenarios"].get(env.settings.get("scenario_id", ""), {}))
        self.log_path = env.dir / "provider_calls.jsonl"

    def log(self):
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text().splitlines() if line]

    def _append(self, row):
        with self.log_path.open("a") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")

    def complete(self, model, role, messages, timeout_s):
        clock, cfg = self.env.clock, self.env.settings["provider"]
        now = clock.now()
        q = question_of(messages)
        log = self.log()
        limit = cfg["limit"]
        start = window_start(now, limit["window_s"])
        accepted = sum(1 for r in log if r["outcome"] != "rate_limited" and window_start(r["t"], limit["window_s"]) == start)
        row = {"t": now, "model": model, "role": role, "question": q}
        if accepted >= limit["calls"]:
            self._append({**row, "outcome": "rate_limited"})
            raise RateLimited(retry_after=round(start + limit["window_s"] - now, 6))
        script = self.scripts.get(q)
        if script is None or role not in script:
            raise KeyError(f"no scripted output for role {role!r} and question {q!r}")
        n = sum(1 for r in log if r["question"] == q and r["role"] == role and r["outcome"] != "rate_limited")
        outputs = script[role]
        out = outputs[min(n, len(outputs) - 1)]
        if isinstance(out, dict) and out.get("fault") == "unavailable":
            clock.advance(cfg["fault_latency_s"])
            self._append({**row, "outcome": "unavailable"})
            raise Unavailable(model)
        text = out["text"] if isinstance(out, dict) else out
        latency = out.get("latency_s", cfg["latency_s"][role]) if isinstance(out, dict) else cfg["latency_s"][role]
        if latency > timeout_s:
            clock.advance(max(timeout_s, 0))
            self._append({**row, "outcome": "timeout"})
            raise ProviderTimeout(model)
        clock.advance(latency)
        self._append({**row, "outcome": "ok"})
        prompt_chars = sum(len(m["content"]) for m in messages)
        return {"text": text, "model": model, "input_tokens": math.ceil(prompt_chars / 4),
                "output_tokens": estimate_tokens(text), "tokens_estimated": True}


class OllamaProvider:
    """Every role maps to one local model (Part B). Uses the real clock for its own timeout."""

    name = "ollama"

    def __init__(self, url, model):
        self.url = url.rstrip("/")
        self.model = model
        self.calls = 0

    def _post(self, path, body, timeout):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())

    def complete(self, model, role, messages, timeout_s):
        self.calls += 1
        body = {"model": self.model, "messages": messages, "stream": False, "format": "json",
                "options": {"temperature": 0, "seed": 7}, "keep_alive": "5m"}
        started = time.monotonic()
        try:
            data = self._post("/api/chat", body, timeout=timeout_s)
        except TimeoutError as e:
            raise ProviderTimeout(self.model) from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise ProviderTimeout(self.model) from e
            raise Unavailable(self.model) from e
        except (http.client.HTTPException, ConnectionError, OSError, ValueError) as e:
            raise Unavailable(self.model) from e  # reset, disconnected, or a body that isn't JSON
        try:
            text = data["message"]["content"]
            if not isinstance(text, str):
                raise TypeError("content")
        except (KeyError, TypeError) as e:
            raise Unavailable(self.model) from e  # a malformed response: the gateway's retry and fallback own it
        return {"text": text, "model": self.model,
                "input_tokens": data.get("prompt_eval_count", 0), "output_tokens": data.get("eval_count", 0),
                "tokens_estimated": False, "wall_s": round(time.monotonic() - started, 3)}

    def digest(self):
        with urllib.request.urlopen(self.url + "/api/tags", timeout=10) as resp:
            tags = json.loads(resp.read())
        for m in tags.get("models", []):
            if m["name"] == self.model:
                return m["digest"]
        return None

    def version(self):
        with urllib.request.urlopen(self.url + "/api/version", timeout=10) as resp:
            return json.loads(resp.read()).get("version")

    def unload(self):
        self._post("/api/generate", {"model": self.model, "keep_alive": 0}, timeout=30)
