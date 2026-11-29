"""A stand-in for a provider's client library (SDK).

Like the official Python SDKs of both major providers (Article #37), it retries by default: 2 retries, so 3
attempts, on "overloaded" and rate-limit errors, with backoff (0.5 s, then 1.0 s). The application chooses the
setting when it creates the client; the default is the library's decision, not the team's. The timeout applies to
each attempt, not to the whole call.
"""

from provider import Overloaded, RateLimited

BACKOFF_S = (0.5, 1.0, 2.0, 4.0)


class Client:
    def __init__(self, rt, provider, max_retries=2):
        self.rt = rt
        self.provider = provider
        self.max_retries = max_retries
        self.attempts = 0

    def create(self, *, model, messages, stream=False, timeout=None, on_chunk=None):
        retries = 0
        while True:
            self.attempts += 1
            try:
                return self.provider.complete(model=model, messages=messages, stream=stream, timeout=timeout,
                                              on_chunk=on_chunk)
            except (Overloaded, RateLimited):
                if retries >= self.max_retries:
                    raise
                self.rt.sleep(BACKOFF_S[min(retries, len(BACKOFF_S) - 1)])
                retries += 1
