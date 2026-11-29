"""A scripted model provider: the stand-in for a hosted model API.

No model runs. The provider recognises the prompt it is sent by its exact text (from `prompts.json`), finds the
customer's question in the last user message, and returns the scripted output from `fixtures.json`:

- by role and prompt version, then by question;
- for agent calls, by how many tool results the conversation already holds;
- for a follow-up, by whether the earlier turn is in the messages it was sent;
- for the import tagger, one output for every article;
- for a few entries, by whether a marker is in the messages (whose help center or records the model was shown);
- for a model snapshot with its own entries (`role/version@model`), those first.

A model snapshot can be retired: after its date, a call naming it fails.

A prompt or question it was not scripted for raises `NoScript`: the scripted model only knows what it was given.

It enforces its own account-wide rate limit (calls per fixed window), can be told to answer "overloaded" during a
window of time, and logs every attempt it receives, in its own log, apart from anything the system records. Its
latencies come from `settings.json`; it waits on the virtual clock.
"""

import json
import math


class ProviderError(Exception):
    pass


class Overloaded(ProviderError):
    pass


class RateLimited(ProviderError):
    def __init__(self, retry_after):
        super().__init__(f"rate limited, retry after {retry_after:.1f} s")
        self.retry_after = retry_after


class ProviderTimeout(ProviderError):
    pass


class NoScript(ProviderError):
    pass


class ModelRetired(ProviderError):
    pass


def _epoch(iso):
    from datetime import datetime

    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def estimate_tokens(text):
    return max(1, math.ceil(len(text) / 4))


class Provider:
    def __init__(self, rt, settings, prompts, fixtures):
        self.rt = rt
        self.settings = settings
        self.models = set(settings["models"])
        self.retirements = {m: _epoch(d) for m, d in settings.get("retirements", {}).items()}
        self.prompt_index = {p["text"]: (p["role"], p["version"]) for p in prompts}
        self.questions = fixtures["questions"]
        self.outputs = fixtures["outputs"]
        self.log = []
        self.overloaded_windows = []
        self.slow_once = {}  # key (role, marker) -> latency for the first matching call
        self._window_start = None
        self._window_calls = 0

    # -- configuration by scenarios --------------------------------------------------------------------------------
    def overload(self, start, end):
        self.overloaded_windows.append((float(start), float(end)))

    def slow_first_call(self, role, marker, latency):
        self.slow_once[(role, marker)] = float(latency)

    # -- the API ---------------------------------------------------------------------------------------------------
    def complete(self, *, model, messages, stream=False, timeout=None, on_chunk=None):
        started = self.rt.now()
        role, version = self._identify_prompt(messages)
        key = self._identify_input(role, messages)
        entry = {"at": started, "model": model, "role": role, "prompt_version": version, "input": key,
                 "stream": bool(stream)}
        fault_latency = self.settings["fault_latency_s"]

        if model not in self.models:
            self._fail(entry, "unknown_model", fault_latency, timeout)
            raise NoScript(f"unknown model {model}")
        if model in self.retirements and started >= self.retirements[model]:
            self._fail(entry, "model_retired", fault_latency, timeout)
            raise ModelRetired(f"{model} was retired")
        if any(a <= started < b for a, b in self.overloaded_windows):
            self._fail(entry, "overloaded", fault_latency, timeout)
            raise Overloaded("overloaded")
        retry_after = self._take_rate_slot(started)
        if retry_after is not None:
            self._fail(entry, "rate_limited", fault_latency, timeout)
            raise RateLimited(retry_after)

        output = self._script(role, version, key, messages, model)
        content = json.dumps(output, sort_keys=True)
        latency = self._latency(role, key)
        tokens_in = sum(estimate_tokens(m.get("content", "")) for m in messages)
        tokens_out = estimate_tokens(content)
        entry.update(tokens_in=tokens_in, tokens_out=tokens_out)

        if timeout is not None and latency > timeout:
            self.rt.sleep(timeout)
            entry.update(outcome="timeout", ended=self.rt.now(), tokens_out=0)
            self.log.append(entry)
            raise ProviderTimeout("timed out")

        if stream and role == "drafter" and isinstance(output, dict) and "answer" in output:
            self._stream(output, latency, on_chunk)
        else:
            self.rt.sleep(latency)
        entry.update(outcome="ok", ended=self.rt.now())
        self.log.append(entry)
        return {"content": content, "model": model, "tokens_in": tokens_in, "tokens_out": tokens_out}

    # -- helpers ---------------------------------------------------------------------------------------------------
    def _fail(self, entry, outcome, latency, timeout):
        wait = latency if timeout is None else min(latency, timeout)
        self.rt.sleep(wait)
        entry.update(outcome=outcome, ended=self.rt.now(), tokens_in=0, tokens_out=0)
        self.log.append(entry)

    def _take_rate_slot(self, now):
        limit = self.settings["limit"]
        window = limit["window_s"]
        start = math.floor(now / window) * window
        if start != self._window_start:
            self._window_start, self._window_calls = start, 0
        if self._window_calls >= limit["calls"]:
            return start + window - now
        self._window_calls += 1
        return None

    def _identify_prompt(self, messages):
        if not messages or messages[0].get("role") != "system":
            raise NoScript("no system prompt")
        found = self.prompt_index.get(messages[0]["content"])
        if found is None:
            raise NoScript("unknown prompt")
        return found

    def _identify_input(self, role, messages):
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        if role == "tagger":
            for word in last_user.split():
                if word.startswith("kb-"):
                    return word.rstrip(":")
            raise NoScript("no article id")
        matches = [k for k, q in self.questions.items() if q in last_user]
        if not matches:
            raise NoScript("unknown question")
        return max(matches, key=lambda k: len(self.questions[k]))

    def _script(self, role, version, key, messages, model=None):
        table = self.outputs.get(f"{role}/{version}")
        if table is None:
            raise NoScript(f"no script for {role}/{version}")
        overlay = self.outputs.get(f"{role}/{version}@{model}", {})
        entry = overlay.get(key, table.get(key, table.get("*")))
        if entry is None:
            raise NoScript(f"no script for {role}/{version}/{key}")
        if isinstance(entry, list):  # agent steps, by the number of tool results so far
            steps = sum(1 for m in messages if m.get("role") == "tool")
            return entry[min(steps, len(entry) - 1)]
        if isinstance(entry, dict) and "by_context" in entry:
            seen = any(entry["by_context"] in m.get("content", "") for m in messages)
            return entry["match" if seen else "else"]
        if isinstance(entry, dict) and "with_history" in entry:
            earlier = self.questions[entry["history_question"]]
            seen = any(earlier in m.get("content", "") for m in messages[1:-1])
            return entry["with_history" if seen else "without_history"]
        return entry

    def _latency(self, role, key):
        latency = self.settings["latency_s"][role]
        slow = self.slow_once.pop((role, key), None)
        return latency if slow is None else slow

    def _stream(self, output, latency, on_chunk):
        sentences = split_sentences(output["answer"])
        ttft = self.settings["stream_ttft_s"]
        self.rt.sleep(ttft)
        step = (latency - ttft) / max(1, len(sentences))
        for sentence in sentences:
            self.rt.sleep(step)
            if on_chunk is not None:
                on_chunk(sentence)


def split_sentences(text):
    sentences, current = [], ""
    for part in text.replace("? ", "?\n").replace(". ", ".\n").replace("! ", "!\n").split("\n"):
        current = part.strip()
        if current:
            sentences.append(current)
    return sentences
