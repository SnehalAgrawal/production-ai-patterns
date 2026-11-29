"""The model call: the only code in the system that reaches the model provider.

Every failure on the way becomes one exception type, LLMError, so the rest of the application has a single thing to
handle. The provider's client library is created here with its default retry setting.
"""


class LLMError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def chat(world, settings, *, model, messages, timeout=None, stream=False, on_chunk=None):
    """`timeout` is what is left of the caller's deadline. With `stream`, `on_chunk` receives each piece of text as
    it arrives."""
    client = world.sdk(max_retries=settings["sdk_max_retries"])
    try:
        result = client.create(model=model, messages=messages, timeout=timeout, stream=stream, on_chunk=on_chunk)
    except Exception as error:  # every provider or library failure becomes one type
        raise LLMError(type(error).__name__) from error
    return {"content": result["content"], "model": result["model"], "tokens_in": result["tokens_in"],
            "tokens_out": result["tokens_out"]}
