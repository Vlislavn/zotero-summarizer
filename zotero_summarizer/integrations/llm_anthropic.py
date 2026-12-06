"""Native Anthropic messages-API client implementing the LLMClient protocol.

A drop-in alternative to ``InstrumentedLLMClient`` (the OpenAI-compatible
wrapper) for providers of ``type: anthropic``. Exposes the same two-method
surface every triage/quality call site relies on:

- ``prompt(text) -> str`` — raw text completion.
- ``pydantic_prompt(text, pydantic_model) -> instance`` — structured output,
  validated against ``pydantic_model`` via the SDK's ``messages.parse`` helper.

Layering: this is an external-system client, so it lives in ``integrations/``
and imports nothing from ``services/``/``api/``. The ``anthropic`` SDK is a lazy
import (mirroring the OnPrem lazy-load in ``services/_adapters.py``) so an
environment without the package only fails when an Anthropic provider is
actually used — keeping startup robust.

Notes for Opus 4.7/4.8: ``temperature``/``top_p``/``top_k`` are removed and
return 400, so this client does NOT send a temperature — determinism is not
tunable on those models. Extended thinking is off by default but enabled when a
``thinking_budget`` is passed (from the provider's ``thinking_effort``); a
concise system instruction keeps the response to just the requested content.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from threading import Lock
from typing import Any

LOGGER = logging.getLogger("zotero_summarizer.llm")

# Stable instruction sent as the (cacheable) system block. Kept terse so models
# that omit thinking don't pad the response with reasoning prose.
_SYSTEM = (
    "You are a precise research-paper triage assistant. Follow the user's "
    "instructions exactly and return only the content they ask for, with no "
    "preamble or commentary."
)

# Generous default request timeout (seconds): triage/quality calls run in
# background workers and can take minutes on reasoning models. A roomy timeout
# also suppresses the SDK's large-max_tokens non-streaming guard.
_DEFAULT_TIMEOUT_SECS = 600.0


class AnthropicLLMClient:
    """LLMClient over the native Anthropic messages API (see module docstring)."""

    journal_route: tuple[str | None, str | None, bool] = (None, None, False)

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None,
        max_tokens: int = 4096,
        base_url: str | None = None,
        timeout: float = _DEFAULT_TIMEOUT_SECS,
        thinking_budget: int | None = None,
        verification: bool = False,
        before_request: Any = None,
        request_owner: Any = None,
        no_auth: bool = False,
    ) -> None:
        import anthropic  # lazy: optional dependency

        self._request = None
        self._api_key = api_key
        self._invocation = Lock()
        self._request_owner = request_owner
        if verification and request_owner is None:
            from functools import partial
            from uuid import uuid4
            from .llm_requests import RequestInventory, _generation_endpoint

            inventory = RequestInventory(uuid4().hex, before_start=before_request)
            endpoint = _generation_endpoint(base_url or "https://api.anthropic.com", "/v1/messages")
            self._request_owner = partial(inventory.expect, "direct-verification", model, endpoint, local=False)
        transport = None
        if verification:
            from .llm_requests import verification_http_client

            transport = verification_http_client(self._transport_started)
        options = {'api_key': api_key,
                   'base_url': (base_url or 'https://api.anthropic.com') if verification else (base_url or None)}
        if verification:
            options.update(max_retries=0, http_client=transport)
        if no_auth:
            from .llm_transport import owned_http_client

            if transport is not None:
                transport.close()
            transport = owned_http_client(base_url or 'https://api.anthropic.com', None, timeout=timeout,
                                          native=True, before_send=self._transport_started if verification else None)
        try:
            # SDK construction inspects an ambient active-config pointer even with
            # explicit empty credentials. Only declared no-auth uses native HTTP.
            self._client = transport if no_auth else anthropic.Anthropic(timeout=timeout, **options)
        except BaseException:
            if transport is not None:
                transport.close()
            raise
        self._model = model
        self._verification = verification
        self._no_auth = no_auth
        self._base_url = base_url or 'https://api.anthropic.com'
        self._before_request = before_request
        self._thinking_budget = thinking_budget
        # Extended thinking requires max_tokens > budget_tokens; clamp up so a
        # roomy thinking budget can't starve the actual answer. None → unchanged.
        self._max_tokens = (
            max(max_tokens, thinking_budget + 1024) if thinking_budget else max_tokens
        )

    def _thinking_kwargs(self) -> dict[str, Any]:
        """Extended-thinking request kwarg when a budget is configured, else empty.

        Omitting it entirely is the default-off behavior; ``temperature`` stays
        unset (the API requires that when thinking is enabled, and Opus rejects
        it regardless)."""
        if self._thinking_budget is None:
            return {}
        return {"thinking": {"type": "enabled", "budget_tokens": self._thinking_budget}}

    @staticmethod
    def _system_blocks() -> list[dict[str, Any]]:
        return [{"type": "text", "text": _SYSTEM, "cache_control": {"type": "ephemeral"}}]

    def _log_usage(self, kind: str, usage: Any) -> None:
        LOGGER.info(
            "Anthropic %s input_tokens=%s output_tokens=%s cache_read=%s",
            kind,
            getattr(usage, "input_tokens", "?"),
            getattr(usage, "output_tokens", "?"),
            getattr(usage, "cache_read_input_tokens", 0),
        )

    def close(self) -> None:
        self._client.close()

    def _transport_started(self, request):
        from .llm_transport import own_headers

        if self._before_request:
            self._before_request()
        own_headers(request, self._api_key, native=True)
        if self._request is None:
            raise ValueError("Verification transport has no expected request")
        self._request.transport_started(request)

    @contextmanager
    def _owned_invocation(self):
        if self._before_request is not None:
            self._before_request()
        if not self._verification:
            yield
            return
        from .llm_requests import begin_owned_invocation

        self._request = begin_owned_invocation(self._invocation, self._request_owner)
        try:
            yield
        finally:
            self._request = None
            self._invocation.release()

    def _verify_response(self, response: Any) -> None:
        from .llm_callbacks import observe_native_completion

        observe_native_completion(response)
        if self._request is not None:
            self._request.terminal(response.model, response.stop_reason)
        if self._no_auth and response.stop_reason not in {'end_turn', 'stop_sequence'}:
            raise ValueError('Native response did not establish a successful terminal reason')
        if self._verification and (response.model != self._model or response.stop_reason not in {"end_turn", "stop_sequence"}):
            raise ValueError("Verification model identity or successful terminal reason was not established")

    def _message(self, prompt, output_format=None):
        payload = dict(model=self._model, max_tokens=self._max_tokens,
                       system=self._system_blocks(), messages=[{'role': 'user', 'content': prompt}],
                       **self._thinking_kwargs())
        if self._no_auth:
            from ._anthropic_http import message

            return message(self._client, self._base_url, payload, output_format=output_format)
        if output_format is not None:
            return self._client.messages.parse(**payload, output_format=output_format)
        return self._client.messages.create(**payload)

    def prompt(self, prompt: str, **kwargs: Any) -> str:
        with self._owned_invocation():
            resp = self._message(prompt)
            self._verify_response(resp)
        self._log_usage("prompt", resp.usage)
        return "".join(block.text for block in resp.content if block.type == "text")

    def pydantic_prompt(self, prompt: str, pydantic_model: Any, **kwargs: Any) -> Any:
        with self._owned_invocation():
            resp = self._message(prompt, pydantic_model)
            self._verify_response(resp)
        self._log_usage("pydantic_prompt", resp.usage)
        parsed = resp.parsed_output
        if parsed is None:
            # A refusal or truncation left no structured output. Fail loudly —
            # callers expect a validated instance, never None.
            raise RuntimeError(
                f"Anthropic structured output was empty for {pydantic_model.__name__} "
                f"(stop_reason={resp.stop_reason!r})"
            )
        return parsed
