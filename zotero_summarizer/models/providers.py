"""Provider profiles and default/per-stage model routing data."""

from __future__ import annotations

from enum import Enum
import hashlib
import json
from ipaddress import ip_address
from socket import inet_aton
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

__all__ = [
    "STAGES",
    "ROUTABLE_STAGES",
    "DefaultModelConfig",
    "LLMRoutingConfig",
    "LLMCapability",
    "ProviderConfig",
    "ProviderType",
    "ResolvedStage",
    "StageModelConfig",
    "resolve_stage",
]

# User-routable stages shown in Settings / connection / setup surfaces.
STAGES = ("feed", "backlog", "deep_review")
# Every resolvable stage, including the operational ``card`` stage (Todo #92),
# which is deliberately NOT a user-facing connection/admission stage.
ROUTABLE_STAGES = STAGES + ("card",)

class ProviderType(str, Enum):
    openai = "openai"  # OpenAI-compatible chat (reuses build_llm / OnPrem)
    anthropic = "anthropic"  # native Anthropic messages API


class LLMCapability(str, Enum):
    text = "text"
    native_json_schema = "native_json_schema"


class ProviderConfig(BaseModel):
    name: str = Field(
        ..., min_length=1
    )  # registry key, e.g. "local", "remote", "claude"
    type: ProviderType = ProviderType.openai
    base_url: str | None = None  # required for openai; optional for anthropic
    api_key_env: str = Field(
        ..., min_length=1
    )  # env var NAME (never the secret itself)
    auth_mode: Literal['legacy', 'none'] = 'legacy'
    extra_body: dict[str, Any] | None = None
    max_tokens: int = Field(default=4096, ge=1)
    temperature: float = Field(default=0.0, ge=0, le=2)
    thinking_effort: Literal["off", "low", "medium", "high"] | None = None
    lean_deep_review: bool = Field(default=False)
    deep_review_context_window_tokens: int | None = Field(default=None, ge=8192)
    max_sub_concurrency: int | None = Field(default=None, ge=1)
    num_ctx: int | None = Field(default=None, ge=512)
    keep_alive: int | None = Field(default=None)
    structured_output: bool = Field(default=False)
    capabilities: frozenset[LLMCapability] | None = None

    @model_serializer(mode="wrap")
    def _serialize_capabilities(self, handler) -> dict[str, Any]:
        payload = handler(self)
        if self.capabilities is None:
            payload.pop("capabilities", None)
        if self.deep_review_context_window_tokens is None:
            payload.pop('deep_review_context_window_tokens', None)
        if self.auth_mode == 'legacy':
            payload.pop('auth_mode', None)  # retain legacy serialized identities
        return payload

    @property
    def available_capabilities(self) -> frozenset[LLMCapability]:
        """Declared adapter paths, not observed model support or hardware safety."""
        enabled = {LLMCapability.text}
        if self.capabilities is None:
            return frozenset(enabled)
        if self.type == ProviderType.anthropic or self.structured_output:
            enabled.add(LLMCapability.native_json_schema)
        return self.capabilities & enabled

    @model_validator(mode="after")
    def _require_base_url_for_openai(self) -> ProviderConfig:
        if self.type == ProviderType.openai and not (self.base_url or "").strip():
            raise ValueError(
                f"provider {self.name!r} is type=openai and requires base_url"
            )
        return self

    @property
    def thinking_on(self) -> bool:
        """Only an explicit ``off`` disables reasoning."""
        return self.thinking_effort != "off"

    @property
    def host(self) -> str | None:
        """Configured hostname only, without URL credentials, path or port."""
        base = (self.base_url or "").strip()
        try:
            return urlsplit(base if "://" in base else f"//{base}").hostname
        except ValueError:
            return None

    @property
    def is_local(self) -> bool:
        """Literal local endpoints share concurrency, credential and admission rules."""
        raw = (self.base_url or "").strip()
        if not raw:
            return False
        # base_url may omit a scheme ("localhost:11434/v1"); urlsplit needs one
        # to populate .hostname, so prepend a dummy scheme when absent.
        # A malformed URL raises ValueError here on purpose: probes report it as a failed check.
        if "://" not in raw:
            raw = "http://" + raw
        host = (urlsplit(raw).hostname or "").lower().rstrip(".")
        if host == "localhost" or host.endswith(".localhost"):
            return True
        try:
            address = ip_address(host)
        except ValueError:
            try:
                address = ip_address(inet_aton(host))  # numeric shorthand only; no DNS
            except OSError:
                return False
        address = getattr(address, "ipv4_mapped", None) or address
        return address.is_loopback or address.is_unspecified


class StageModelConfig(BaseModel):
    """Per-stage selection. Either field left ``None`` inherits the global default."""

    provider: str | None = None  # provider NAME (must exist in the registry)
    model: str | None = None


class DefaultModelConfig(BaseModel):
    """The fallback provider+model every stage inherits unless it overrides."""

    provider: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)


class LLMRoutingConfig(BaseModel):
    """Top-level routing block (``goals.yaml: llm_routing``).

    Optional in the file: when absent, ``GoalsConfig`` synthesizes it from the
    legacy flat ``llm:`` block so existing configs keep working unchanged.
    """

    providers: list[ProviderConfig] = Field(default_factory=list)
    default: DefaultModelConfig
    feed: StageModelConfig = Field(default_factory=StageModelConfig)
    backlog: StageModelConfig = Field(default_factory=StageModelConfig)
    deep_review: StageModelConfig = Field(default_factory=StageModelConfig)
    deep_review_fallback: DefaultModelConfig | None = None  # saved pair, not a stage
    # Operational Today-card stage (Todo #92). Not part of the deep-review
    # identity allowlist (#88): a card-model change must never stale a review.
    card: StageModelConfig = Field(default_factory=StageModelConfig)

    @model_validator(mode="after")
    def _validate_refs(self) -> LLMRoutingConfig:
        names = [p.name for p in self.providers]
        if len(set(names)) != len(names):
            raise ValueError("provider names must be unique")
        known = set(names)
        if self.default.provider not in known:
            raise ValueError(
                f"default.provider {self.default.provider!r} is not in the providers registry"
            )
        for target in (*ROUTABLE_STAGES, "deep_review_fallback"):
            selection = getattr(self, target)
            if selection is not None and selection.provider is not None and selection.provider not in known:
                raise ValueError(
                    f"{target}.provider {selection.provider!r} is not in the providers registry"
                )
        return self

    def provider_by_name(self, name: str) -> ProviderConfig:
        for provider in self.providers:
            if provider.name == name:
                return provider
        raise KeyError(f"unknown provider {name!r}")


class ResolvedStage(BaseModel):
    """A stage's effective provider profile + model after inheritance."""

    model_config = ConfigDict(extra="forbid")

    stage: str
    provider: ProviderConfig
    model: str

    def fingerprint(self) -> str:
        """Effective processing identity, without reading any credential value."""
        payload = json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()


def resolve_stage(routing: LLMRoutingConfig, stage: str) -> ResolvedStage:
    """Resolve ``stage`` (one of :data:`ROUTABLE_STAGES`) to its effective
    provider+model, inheriting any unset field from ``routing.default``."""
    if stage not in ROUTABLE_STAGES:
        raise ValueError(f"unknown stage {stage!r}; expected one of {ROUTABLE_STAGES}")
    selection: StageModelConfig = getattr(routing, stage)
    provider_name = selection.provider or routing.default.provider
    model = selection.model or routing.default.model
    return ResolvedStage(
        stage=stage, provider=routing.provider_by_name(provider_name), model=model
    )
