"""Observe completion metadata before OnPrem reduces responses to plain text."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from threading import Lock

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from .llm import LOGGER
from .llm_requests import begin_owned_invocation

_OBSERVER = ContextVar('completion_observer', default=None)


@contextmanager
def observe_completions(consume):
    token = _OBSERVER.set(consume)
    try:
        yield
    finally:
        _OBSERVER.reset(token)


def observe_native_completion(response: Any) -> None:
    """Adapt Anthropic's terminal metadata to the same observation hook, without text."""
    observer = _OBSERVER.get()
    if observer is None:
        return
    from langchain_core.outputs import Generation

    usage = getattr(response, 'usage', None)
    observed = {name: getattr(usage, attr, None) for name, attr in (
        ('prompt_tokens', 'input_tokens'), ('completion_tokens', 'output_tokens'),
        ('cache_read_input_tokens', 'cache_read_input_tokens'),
    )}
    if type(observed['prompt_tokens']) is int:
        observed['prompt_tokens'] += sum(getattr(usage, key, 0) or 0 for key in (
            'cache_creation_input_tokens', 'cache_read_input_tokens'))
    observer(LLMResult(generations=[[Generation(text='', generation_info={
        'finish_reason': getattr(response, 'stop_reason', None)})]],
        llm_output={'token_usage': observed, 'model_name': getattr(response, 'model', None)}))


class LLMOutputTruncated(RuntimeError):
    """The provider explicitly reported an exhausted output budget."""


class CompletionGuard(BaseCallbackHandler):
    raise_error = True
    run_inline = True

    def __init__(self, *, expected_model: str | None = None, request_owner=None):
        self.expected_model = expected_model
        self.completed = False
        self._request_owner = request_owner
        self._request = None
        self._invocation = Lock()

    def begin_request(self):
        self._request = begin_owned_invocation(self._invocation, self._request_owner)
        self.completed = False

    def finish_request(self):
        if not self.completed:
            raise ValueError("Verification received no observed completion metadata")

    def end_request(self):
        self._request = None
        self._invocation.release()

    def refuse_before_dispatch(self):
        if self._request is not None:
            self._request.refuse_before_dispatch()

    def transport_started(self, request):
        if self._request is None:
            raise ValueError("Verification transport has no expected request")
        self._request.transport_started(request)

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        if self._request is not None:
            self._request.native_started(run_id)

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        from openai import LengthFinishReasonError
        from langchain_core.messages import AIMessage
        from langchain_core.outputs import ChatGeneration

        if not isinstance(error, LengthFinishReasonError):
            return
        completion = error.completion
        if len(completion.choices) != 1 or completion.choices[0].finish_reason != 'length':
            return
        response = LLMResult(generations=[[ChatGeneration(
            message=AIMessage(content='', response_metadata={'model_name': completion.model}),
            generation_info={'finish_reason': 'length'})]], llm_output={
                'token_usage': completion.usage.model_dump() if completion.usage else {},
                'native_completion_source': 'sdk_length_error'})
        self._receive_completion(response, native_id=kwargs.get('run_id'))

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        self._receive_completion(response, native_id=kwargs.get('run_id'))

    def _receive_completion(self, response: LLMResult, *, native_id) -> None:
        if self.expected_model is not None:
            if len(response.generations) != 1 or len(response.generations[0]) != 1:
                raise ValueError("Verification requires one observed response")
            generation = response.generations[0][0]
            metadata = getattr(getattr(generation, "message", None), "response_metadata", {}) or {}
            observed = metadata.get("model_name") or metadata.get("model") or (response.llm_output or {}).get("model_name")
            reason = (generation.generation_info or {}).get("finish_reason")
            if self._request is not None:
                self._request.terminal(observed, reason, native_id=native_id, native_required=True)
        usage = (response.llm_output or {}).get("token_usage", {})
        observer = _OBSERVER.get()
        if observer is not None:
            observer(response)
        for generations in response.generations:
            for generation in generations:
                reason = (generation.generation_info or {}).get("finish_reason")
                LOGGER.info(
                    "LLM completion finish_reason=%s prompt_tokens=%s completion_tokens=%s",
                    reason, usage.get("prompt_tokens"), usage.get("completion_tokens"),
                )
                if reason == "length":
                    raise LLMOutputTruncated(
                        "LLM response exhausted its output token limit (finish_reason=length). "
                        "Reduce thinking effort or increase the provider's max_tokens; "
                        "the incomplete response was not accepted."
                    )
        if self.expected_model is not None:
            if observed != self.expected_model or reason != "stop":
                raise ValueError("Verification model identity or successful terminal reason was not established")
            self.completed = True
