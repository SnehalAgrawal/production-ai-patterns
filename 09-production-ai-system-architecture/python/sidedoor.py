"""A side door to the model, kept on purpose for scenario F3: a script that calls the provider directly,
outside the gateway. Its calls are missing from the ledger, the quotas and the traces.

test_architecture.py names this module as the one import of providers outside the gateway. Don't copy it.
"""

from providers import ScriptedProvider


def call_directly(env, question, n):
    provider = ScriptedProvider(env)
    for _ in range(n):
        provider.complete("drafter-medium", "drafter", [{"role": "user", "content": "Question: " + question}], 8)
