from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from typing import Any, Protocol

LOGGER = logging.getLogger("zotero_summarizer.llm")

# One-shot recovery from finish_reason=length doubles the reply budget, never above this
# (a conservative cap every current chat provider accepts; a larger declared budget is left alone).
OUTPUT_RETRY_CEILING = 32768


def build_response_format(model: type) -> dict[str, Any]:
    """Decoder-level schema constraint, only for providers declaring support."""
    return {
        "type": "json_schema",
        "json_schema": {
            "name": model.__name__, "schema": model.model_json_schema(), "strict": True,
        },
    }


def to_text(value: Any) -> str:
    """Coerce an LLM reply (str, or a dict carrying one text key) to text."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("output_text", "text", "result", "summary"):
            candidate = value.get(key)
            if isinstance(candidate, str):
                return candidate
        return json.dumps(value, ensure_ascii=False)
    return str(value)


class LLMClient(Protocol):
    def prompt(self, prompt: str, **kwargs: Any) -> Any:
        ...

    def pydantic_prompt(self, prompt: str, pydantic_model: Any, **kwargs: Any) -> Any:
        ...


class InstrumentedLLMClient:
    """Provider-neutral logging wrapper for OpenAI-compatible LLM clients."""

    journal_route: tuple[str | None, str | None, bool] = (None, None, False)

    def __init__(self, inner: LLMClient, *, structured_output: bool = False,
                 verification_guard: Any = None, owned_transport: Any = None,
                 before_request: Any = None, max_tokens: int | None = None,
                 rebuild: Any = None) -> None:
        self._inner = inner
        self.max_tokens = max_tokens
        self._rebuild = rebuild
        self._structured_output = structured_output
        self._verification_guard = verification_guard
        self._owned_transport = owned_transport
        self._before_request = before_request

    def close(self) -> None:
        if self._owned_transport is not None:
            self._owned_transport.close()
            self._owned_transport = None

    def with_larger_output(self) -> InstrumentedLLMClient | None:
        """Sibling client with a doubled, bounded reply budget and otherwise identical settings
        (caller closes it); ``None`` when the budget is unknown, unrebuildable or at the ceiling."""
        if self._rebuild is None or not self.max_tokens:
            return None
        larger = min(self.max_tokens * 2, OUTPUT_RETRY_CEILING)
        return self._rebuild(larger) if larger > self.max_tokens else None

    @contextmanager
    def _verification(self, prompt, kwargs):
        if self._before_request is not None:
            self._before_request()
        if self._verification_guard is None:
            yield
            return
        if (not isinstance(prompt, str) or kwargs.get("attempt_fix") or "fix_llm" in kwargs
                or ("response_format" in kwargs and not isinstance(kwargs["response_format"], dict))):
            raise ValueError("Verification requires an explicit string invocation without implicit repair clients")
        from .llm_requests import owned_request

        with owned_request(self._verification_guard):
            yield

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        return len(text) // 4

    def _log_call(self, label: str, prompt: str, result: Any) -> None:
        LOGGER.info(
            "LLM %s input_tokens≈%d output_tokens≈%d",
            label,
            self._estimate_tokens(prompt),
            self._estimate_tokens(to_text(result)),
        )

    def prompt(self, prompt: str, **kwargs: Any) -> Any:
        with self._verification(prompt, kwargs):
            result = self._inner.prompt(prompt, **kwargs)
        self._log_call("prompt", prompt, result)
        return result

    def pydantic_prompt(self, prompt: str, pydantic_model: Any, **kwargs: Any) -> Any:
        if self._structured_output and "response_format" not in kwargs:
            kwargs["response_format"] = build_response_format(pydantic_model)
        with self._verification(prompt, kwargs):
            result = self._inner.pydantic_prompt(prompt=prompt, pydantic_model=pydantic_model, **kwargs)
        self._log_call("pydantic_prompt", prompt, result)
        return result
