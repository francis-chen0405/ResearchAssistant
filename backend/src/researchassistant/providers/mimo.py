"""OpenAI-compatible JSON-mode adapters for MiMo and the Luna route."""

from __future__ import annotations

import json
import re
import socket
import ssl
import time
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from threading import local
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from researchassistant.agents.analyst import AnalystLLMInput, StatementDraftLLMInput
from researchassistant.agents.planner import PlannerLLMInput
from researchassistant.common.money import parse_exact_usd
from researchassistant.common.research_guidance import (
    ANALYST_GUIDANCE,
    ASSESSED_FINDINGS_GUIDANCE,
    EXCERPT_GUIDANCE,
    SAVED_LEADS_GUIDANCE,
)
from researchassistant.contracts.extraction import V2ExtractionLLMInput
from researchassistant.contracts.models import (
    AmbiguityRecord,
    ClaimDefinition,
    DiscoveryProvider,
    ModelUsageCostBasis,
    ModelUsageMetadata,
    PlannerOutput,
    Score,
    ScoreDecision,
    SearchIntent,
    SearchQuery,
    SectionType,
    Stance,
    StatementDraft,
    StrictModel,
    SynthesisItem,
    SynthesisOutput,
    SynthesisSection,
    V2EvidenceAnalystLLMInput,
    V2SynthesizerInput,
    _derive_ledger_score,
    _expected_placement,
    _is_ledger_eligible,
    validate_planner_provider_selection,
)
from researchassistant.evidence.synthesizer import SynthesizerLLMInput, _item_from_ledger
from researchassistant.providers.bounded_network import (
    DeadlineHTTPTransport,
    DeadlineStream,
    network_deadline,
)
from researchassistant.providers.config import (
    LunaConfig,
    MimoChoiceConfig,
    MimoConfig,
    MimoRouteConfig,
)
from researchassistant.providers.llm import (
    LLMProviderCapabilities,
    LLMRequest,
    LLMStage,
    ModelAlias,
    completion_token_allowance,
)
from researchassistant.providers.model_choices import ModelChoice, completion_limit_for, option_for
from researchassistant.providers.pricing import (
    DIRECT_MIMO_PRICE_CAP,
    CacheTokenPrices,
    ModelPriceCap,
    cache_prices_for_route,
    conservative_token_estimate,
)

if TYPE_CHECKING:
    from researchassistant.providers.model_choices import V3ModelOption

MAX_MODEL_RESPONSE_BYTES = 16 * 1024 * 1024

_SAFE_TRANSPORT_ERROR_TYPES = frozenset(
    {
        "ConnectError",
        "ReadError",
        "WriteError",
        "CloseError",
        "RemoteProtocolError",
        "LocalProtocolError",
        "PoolTimeout",
        "ConnectTimeout",
        "ReadTimeout",
        "WriteTimeout",
    }
)


def _transport_diagnostic(error: httpx.HTTPError) -> str:
    """Return an allowlisted transport label without exception-controlled text."""
    error_type = type(error).__name__
    label = error_type if error_type in _SAFE_TRANSPORT_ERROR_TYPES else "HTTPError"
    cause: BaseException | None = error
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, socket.gaierror):
            return f"{label}; DNS resolution failure"
        if isinstance(cause, ssl.SSLError):
            return f"{label}; TLS failure"
        cause = cause.__cause__ or cause.__context__
    return label


class MimoFailureCode(StrEnum):
    MISSING_CONFIGURATION = "missing_configuration"
    AUTHENTICATION = "authentication_failure"
    TIMEOUT = "timeout"
    RATE_LIMIT = "rate_limit"
    TRANSIENT_OUTAGE = "transient_outage"
    PERMANENT_FAILURE = "permanent_request_failure"
    MALFORMED_RESPONSE = "malformed_success_response"
    MALFORMED_JSON = "malformed_json"
    TRUNCATED = "truncated_output"
    REFUSAL = "provider_refusal"
    SCHEMA = "schema_validation_failure"
    CAPABILITY = "capability_mismatch"
    MODEL_MISMATCH = "returned_model_mismatch"
    MALFORMED_USAGE = "malformed_usage_metadata"
    UNKNOWN_PRICING = "unknown_pricing"
    BUDGET = "cost_ceiling_exceeded"


class MimoProviderError(RuntimeError):
    def __init__(
        self,
        code: MimoFailureCode,
        message: str,
        *,
        retryable: bool,
        http_status: int | None = None,
        request_id: str | None = None,
        retry_after_seconds: float | None = None,
        capacity_overload: bool = False,
        pre_dispatch: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.http_status = http_status
        self.request_id = request_id
        self.retry_after_seconds = retry_after_seconds
        self.capacity_overload = capacity_overload
        self.pre_dispatch = pre_dispatch


class MimoCallMetadata(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    adapter_version: str
    requested_model: str
    returned_model: str
    request_id: str | None = None
    response_id: str
    elapsed_seconds: float = Field(ge=0)
    usage: ModelUsageMetadata
    cost_estimated: bool


class MimoClaimDefinitionResponse(StrictModel):
    claim_text: str = Field(min_length=1)
    population: str = Field(min_length=1)
    jurisdiction: str = Field(min_length=1)
    time_period: str = Field(min_length=1)
    comparison_baseline: str = Field(min_length=1)
    intervention_or_exposure: str = Field(min_length=1)
    causal_or_comparative_meaning: str = Field(min_length=1)


class MimoAmbiguityResponse(StrictModel):
    description: str = Field(min_length=1)
    impact: str = Field(min_length=1)


class MimoSearchQueryResponse(StrictModel):
    stance: Stance
    provider: DiscoveryProvider = DiscoveryProvider.EXA
    intent: SearchIntent = SearchIntent.BROAD_WEB
    query_round: int = Field(ge=1, le=3)
    strategy: str = Field(min_length=1)
    query_text: str = Field(min_length=1)
    exclusion_parameters: str


class MimoPlannerResponse(StrictModel):
    claim_definition: MimoClaimDefinitionResponse
    ambiguities: tuple[MimoAmbiguityResponse, ...]
    search_queries: tuple[MimoSearchQueryResponse, ...] = Field(min_length=1, max_length=12)


class MimoScoreResponse(StrictModel):
    evidence_quality: Score
    claim_fit: Score
    rationale: str = Field(min_length=1)


class MimoStatementDraftResponse(StrictModel):
    draft_statement: str = Field(min_length=1)


class MimoSynthesisSectionResponse(StrictModel):
    section_type: SectionType
    ledger_claim_ids: tuple[UUID, ...] = Field(min_length=1)


class MimoSynthesisResponse(StrictModel):
    sections: tuple[MimoSynthesisSectionResponse, ...] = Field(min_length=1)


class XiaomiMimoAdapter:
    """One physical OpenAI-compatible call; orchestration owns bounded retries."""

    capabilities = LLMProviderCapabilities(
        supports_temperature=True,
        supports_structured_output_control=True,
    )

    def __init__(
        self,
        config: MimoConfig | MimoRouteConfig | LunaConfig,
        *,
        client: httpx.Client | None = None,
        price_cap: ModelPriceCap = DIRECT_MIMO_PRICE_CAP,
        max_call_cost_usd: Decimal = Decimal("1.00"),
        max_call_tokens: int = 1_000_000,
        expected_model_alias: ModelAlias = ModelAlias.MIMO_V25_PRO,
        v3_transport: V3ModelOption | None = None,
    ) -> None:
        provider_label = _provider_label(config)
        if price_cap.model != config.model:
            raise MimoProviderError(
                MimoFailureCode.UNKNOWN_PRICING,
                f"{provider_label} pricing does not cover the configured model",
                retryable=False,
            )
        self._config = config
        self._provider_label = provider_label
        self._client = client or httpx.Client(
            base_url=config.base_url,
            transport=DeadlineHTTPTransport(),
            trust_env=False,
            timeout=httpx.Timeout(config.deadlines.synthesizer_seconds),
            follow_redirects=False,
            headers=_auth_headers(config),
        )
        self._price_cap = price_cap
        self._cache_prices = cache_prices_for_route(config.base_url, config.model)
        self._max_call_cost_usd = parse_exact_usd(max_call_cost_usd)
        self._max_call_tokens = max_call_tokens
        self._expected_model_alias = expected_model_alias
        if v3_transport is not None:
            from researchassistant.providers.model_choices import v3_option_for
            from researchassistant.providers.pricing import v3_price_cap

            if (
                v3_option_for(v3_transport.id) != v3_transport
                or expected_model_alias != v3_transport.id
                or config.model != v3_transport.model
                or config.base_url != v3_transport.base_url
                or price_cap != v3_price_cap(config.model, price_version=v3_transport.price_version)
            ):
                raise MimoProviderError(
                    MimoFailureCode.CAPABILITY,
                    "V3 transport does not match its validated model route",
                    retryable=False,
                )
        self._v3_transport = v3_transport
        if v3_transport is not None:
            from researchassistant.providers.pricing import v3_cache_prices_for_route

            self._cache_prices = v3_cache_prices_for_route(
                config.base_url, config.model, price_version=v3_transport.price_version
            )
        self._thread_state = local()

    def _bounded_response(self, request: LLMRequest, *, deadline: float) -> httpx.Response:
        outgoing = self._client.build_request(
            "POST",
            self._v3_transport.base_url + self._v3_transport.endpoint
            if self._v3_transport
            else "/chat/completions",
            json=_request_payload(request, self._config, self._v3_transport),
            timeout=_deadline_for(request.stage, self._config),
            headers=_auth_headers(self._config),
        )

        # On macOS monotonic time can pause during sleep. Include elapsed wall
        # time so an expired request fails at the first check after waking.
        monotonic_start = time.monotonic()
        wall_clock = getattr(time, "time", time.monotonic)
        wall_start = wall_clock()

        def deadline_clock() -> float:
            return max(time.monotonic(), monotonic_start + (wall_clock() - wall_start))

        def check_deadline() -> None:
            if deadline_clock() >= deadline:
                raise httpx.ReadTimeout("model exceeded absolute stage deadline", request=outgoing)

        with network_deadline(deadline_clock, deadline):
            check_deadline()
            response = self._client.send(outgoing, stream=True, follow_redirects=False)
            try:
                stream = response.extensions.get("network_stream")
                if stream is not None and not isinstance(stream, DeadlineStream):
                    raise MimoProviderError(
                        MimoFailureCode.CAPABILITY,
                        "model client requires the bounded network transport",
                        retryable=False,
                    )
                check_deadline()
                declared = response.headers.get("content-length")
                if declared is not None and (
                    len(declared) > 20
                    or not declared.isascii()
                    or not declared.isdecimal()
                    or int(declared) > MAX_MODEL_RESPONSE_BYTES
                ):
                    raise _malformed("model response exceeds its bounded byte limit")
                content = bytearray()
                for chunk in response.iter_bytes():
                    check_deadline()
                    if len(content) + len(chunk) > MAX_MODEL_RESPONSE_BYTES:
                        raise _malformed("model response exceeds its bounded byte limit")
                    content.extend(chunk)
                check_deadline()
                headers = httpx.Headers(response.headers)
                headers.pop("content-encoding", None)
                headers.pop("content-length", None)
                return httpx.Response(
                    response.status_code,
                    headers=headers,
                    content=bytes(content),
                    request=outgoing,
                    extensions=response.extensions,
                )
            finally:
                response.close()

    def capacity_key(self, request: LLMRequest) -> str:
        # Only the public provider label is exposed in diagnostics, never credentials.
        return self._provider_label

    def generate(self, request: LLMRequest) -> BaseModel:
        self._thread_state.last_failure_usage = None
        if request.model_alias is not self._expected_model_alias:
            raise MimoProviderError(
                MimoFailureCode.CAPABILITY,
                f"{self._provider_label} request does not match its configured logical route",
                retryable=False,
                pre_dispatch=True,
            )
        if self._v3_transport is not None and request.model_alias != self._v3_transport.id:
            raise MimoProviderError(
                MimoFailureCode.CAPABILITY,
                "V3 request does not match its validated model route",
                retryable=False,
                pre_dispatch=True,
            )
        input_estimate = self.conservative_input_tokens(request)
        output_allowance = completion_token_allowance(request, self._config.max_completion_tokens)
        reserved_tokens = input_estimate + output_allowance
        if self._v3_transport is not None and (
            output_allowance > self._v3_transport.max_output_tokens
            or input_estimate > self._v3_transport.max_input_tokens
            or reserved_tokens > self._v3_transport.context_window
        ):
            raise MimoProviderError(
                MimoFailureCode.CAPABILITY,
                "V3 request exceeds the model context or output allowance",
                retryable=False,
                pre_dispatch=True,
            )
        reserved_cost = self._price_cap.upper_bound(
            input_estimate,
            output_allowance,
        )
        if reserved_tokens > self._max_call_tokens or reserved_cost > self._max_call_cost_usd:
            raise MimoProviderError(
                MimoFailureCode.BUDGET,
                (
                    f"{request.stage.value} ({request.model_alias.value}, "
                    f"{output_allowance:,} output tokens) "
                    f"needs {reserved_tokens:,} tokens and ${reserved_cost} against a "
                    f"{self._max_call_tokens:,} token / ${self._max_call_cost_usd} ceiling. "
                    "Shorten input, raise the binding limit or choose a cheaper model."
                    if self._v3_transport
                    else "the conservative direct MiMo reservation exceeds the call ceiling"
                ),
                retryable=False,
                pre_dispatch=True,
            )
        started = time.monotonic()
        try:
            response = self._bounded_response(
                request,
                deadline=started + _deadline_for(request.stage, self._config),
            )
        except httpx.TimeoutException as exc:
            raise MimoProviderError(
                MimoFailureCode.TIMEOUT,
                f"{self._provider_label} request timed out ({_transport_diagnostic(exc)})",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise MimoProviderError(
                MimoFailureCode.TRANSIENT_OUTAGE,
                f"{self._provider_label} connection failed ({_transport_diagnostic(exc)})",
                retryable=True,
            ) from exc
        elapsed = time.monotonic() - started
        self._record_failure_usage(response)
        if response.status_code != 200:
            raise _http_error(response, provider_label=self._provider_label)
        body = _json_object(response, provider_label=self._provider_label)
        if body.get("error"):
            raise MimoProviderError(
                MimoFailureCode.PERMANENT_FAILURE,
                f"{self._provider_label} returned an error payload",
                retryable=False,
            )
        returned_model = body.get("model")
        if returned_model != self._config.model:
            raise MimoProviderError(
                MimoFailureCode.MODEL_MISMATCH,
                f"{self._provider_label} returned a different model identity",
                retryable=False,
            )
        if (
            self._v3_transport is not None
            and self._v3_transport.provider == "openai"
            and body.get("service_tier") not in (None, "default")
        ):
            raise MimoProviderError(
                MimoFailureCode.CAPABILITY,
                "V3 response reported a different service tier",
                retryable=False,
            )
        choice = _single_choice(body, provider_label=self._provider_label)
        finish_reason = choice.get("finish_reason")
        if finish_reason == "length":
            raise MimoProviderError(
                MimoFailureCode.TRUNCATED,
                f"{self._provider_label} output was truncated",
                retryable=True,
            )
        message = choice.get("message")
        if not isinstance(message, dict):
            raise _malformed(f"{self._provider_label} choice did not contain a message")
        if message.get("refusal") or finish_reason == "content_filter":
            raise MimoProviderError(
                MimoFailureCode.REFUSAL,
                f"{self._provider_label} refused the request",
                retryable=False,
            )
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise _malformed(f"{self._provider_label} message content was missing")
        if content.lstrip().startswith("```"):
            raise MimoProviderError(
                MimoFailureCode.MALFORMED_JSON,
                "markdown-fenced JSON is not accepted",
                retryable=True,
            )
        try:
            raw_output = json.loads(content)
        except (ValueError, RecursionError) as exc:
            raise MimoProviderError(
                MimoFailureCode.MALFORMED_JSON,
                f"{self._provider_label} content was not one complete JSON value",
                retryable=True,
            ) from exc
        try:
            semantic_type = _semantic_response_type(request)
            # V3 contracts are strict Python objects but their transport is JSON:
            # arrays and UUID strings must be decoded using the JSON validator.
            # Preserve the historical validation path for the legacy routes.
            semantic_output = (
                semantic_type.model_validate_json(content)
                if self._v3_transport is not None
                else semantic_type.model_validate(raw_output)
            )
            output = _assemble_direct_mimo_output(
                request,
                semantic_output,
                created_at=datetime.now(UTC),
            )
        except (ValidationError, ValueError, TypeError) as exc:
            diagnostics = (
                _schema_diagnostics(exc)
                if isinstance(exc, ValidationError)
                else "semantic_assembly:validation_error"
            )
            raise MimoProviderError(
                MimoFailureCode.SCHEMA,
                (
                    f"{self._provider_label} content failed the semantic response contract "
                    f"(schema diagnostics: {diagnostics})"
                ),
                retryable=True,
            ) from exc
        usage = _usage(
            body.get("usage"),
            self._price_cap,
            self._provider_label,
            cache_prices=self._usage_cache_prices(body),
        )
        if usage.total_tokens is None or usage.total_tokens > self._max_call_tokens:
            raise MimoProviderError(
                MimoFailureCode.BUDGET,
                "reported token usage exceeds the configured call ceiling",
                retryable=False,
            )
        if usage.cost_usd is None or usage.cost_usd > self._max_call_cost_usd:
            raise MimoProviderError(
                MimoFailureCode.BUDGET,
                "estimated cost exceeds the configured call ceiling",
                retryable=False,
            )
        self._thread_state.last_metadata = MimoCallMetadata(
            adapter_version=(
                self._v3_transport.adapter_identity
                if self._v3_transport
                else self._config.adapter_version
            ),
            requested_model=self._config.model,
            returned_model=returned_model,
            request_id=_optional_text(response.headers.get("x-request-id")),
            response_id=str(body.get("id") or "unknown"),
            elapsed_seconds=elapsed,
            usage=usage,
            cost_estimated=True,
        )
        self._thread_state.last_failure_usage = None
        return output

    def conservative_input_tokens(self, request: LLMRequest, minimum_tokens: int = 1) -> int:
        """Estimate the adapter prompt without undercutting a caller's conservative bound."""
        if self._v3_transport is None:
            text = _direct_mimo_prompt(request)
        else:
            # Include the complete adapter envelope and any separately transmitted schema.
            return max(minimum_tokens, v3_input_tokens(request, self._config, self._v3_transport))
        return max(minimum_tokens, conservative_token_estimate(text))

    def usage_for(
        self,
        request: LLMRequest,
        output: BaseModel,
        invocation_record: object,
    ) -> ModelUsageMetadata:
        del request, output, invocation_record
        return self.last_call_metadata().usage

    def last_call_metadata(self) -> MimoCallMetadata:
        metadata = getattr(self._thread_state, "last_metadata", None)
        if not isinstance(metadata, MimoCallMetadata):
            raise MimoProviderError(
                MimoFailureCode.MALFORMED_USAGE,
                f"no completed {self._provider_label} call metadata is available",
                retryable=False,
            )
        return metadata

    def failure_usage_for(self) -> ModelUsageMetadata | None:
        usage = getattr(self._thread_state, "last_failure_usage", None)
        return usage if isinstance(usage, ModelUsageMetadata) else None

    def _record_failure_usage(self, response: httpx.Response) -> None:
        try:
            body = response.json()
            if not isinstance(body, dict) or body.get("usage") is None:
                return
            if self._v3_transport is not None and (
                body.get("model") != self._config.model
                or (
                    self._v3_transport.provider == "openai"
                    and body.get("service_tier") not in (None, "default")
                )
            ):
                return
            usage = _usage(
                body["usage"],
                self._price_cap,
                self._provider_label,
                cache_prices=self._usage_cache_prices(body),
            )
        except Exception:
            return
        self._thread_state.last_failure_usage = usage

    def _usage_cache_prices(self, body: dict[str, Any]) -> CacheTokenPrices | None:
        if self._v3_transport is None:
            return self._cache_prices
        if self._v3_transport.provider == "openai" and body.get("service_tier") != "default":
            return None
        raw = body.get("usage")
        if not isinstance(raw, dict):
            return None
        details = raw.get("prompt_tokens_details")
        if details is None:
            return self._cache_prices
        prompt = raw.get("prompt_tokens")
        if not isinstance(details, dict) or isinstance(prompt, bool) or not isinstance(prompt, int):
            return None
        if "cached_tokens" in details and _cached_prompt_tokens(raw, prompt) is None:
            return None
        cached = _cached_prompt_tokens(raw, prompt)
        if "cache_write_tokens" in details and (
            cached is None or _cache_write_tokens(raw, prompt - cached) is None
        ):
            return None
        return self._cache_prices


def _chat_payload(
    model: str, content: str, allowance: int, option: V3ModelOption | None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "response_format": {"type": "json_object"},
        "stream": False,
        "max_completion_tokens": allowance,
    }
    if option is not None:
        if option.provider == "openai":
            payload["reasoning_effort"] = option.reasoning_effort
            payload["service_tier"] = "default"
        else:
            payload["thinking"] = {"type": "enabled"}
    return payload


def _serialized_input_tokens(payload: dict[str, Any]) -> int:
    return conservative_token_estimate(
        json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    )


def v3_minimum_input_tokens(option: V3ModelOption, allowance: int) -> int:
    """Even an empty message reserves the serialized Chat envelope. Prompts add to it."""
    return _serialized_input_tokens(_chat_payload(option.model, "", allowance, option))


def v3_input_tokens(
    request: LLMRequest,
    config: MimoConfig | MimoRouteConfig | LunaConfig,
    option: V3ModelOption,
) -> int:
    """Bound the complete serialized V3 request without creating an HTTP client."""
    payload = _request_payload(request, config, option)
    return max(
        conservative_token_estimate(request.rendered_prompt),
        _serialized_input_tokens(payload),
    )


def _request_payload(
    request: LLMRequest,
    config: MimoConfig | MimoRouteConfig | LunaConfig,
    v3_transport: V3ModelOption | None = None,
) -> dict[str, Any]:
    allowance = completion_token_allowance(request, config.max_completion_tokens)
    payload = _chat_payload(config.model, _direct_mimo_prompt(request), allowance, v3_transport)
    if v3_transport is not None:
        if (
            request.model_alias != v3_transport.id
            or config.model != v3_transport.model
            or config.base_url != v3_transport.base_url
            or config.max_completion_tokens != completion_limit_for(request.stage)
            or allowance != config.max_completion_tokens
        ):
            raise MimoProviderError(
                MimoFailureCode.CAPABILITY,
                "V3 request does not match its validated model route",
                retryable=False,
            )
        if v3_transport.json_mode == "json_schema" and v3_transport.provider == "openai":
            response_type = _semantic_response_type(request)
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_type.__name__,
                    "strict": False,
                    "schema": response_type.model_json_schema(),
                },
            }
        elif v3_transport.json_mode != "json_object":
            raise MimoProviderError(
                MimoFailureCode.CAPABILITY,
                "V3 JSON response mode is unavailable",
                retryable=False,
            )
        return payload
    if request.generation.temperature is not None and not isinstance(
        config, (LunaConfig, MimoChoiceConfig)
    ):
        payload["temperature"] = request.generation.temperature
    if isinstance(config, LunaConfig):
        if config.provider_name == "openai":
            payload["reasoning_effort"] = option_for(
                ModelChoice(request.model_alias.value)
            ).reasoning_effort
        else:
            payload["reasoning_effort"] = "high"
        if config.base_url == "https://api.openai.com/v1":
            payload["service_tier"] = "default"
    elif isinstance(config, MimoChoiceConfig):
        payload["thinking"] = {"type": "enabled"}
    return payload


def _auth_headers(
    config: MimoConfig | MimoRouteConfig | LunaConfig,
) -> dict[str, str]:
    """Select the configured provider's authentication header without changing routing."""
    if isinstance(config, LunaConfig):
        return {"Authorization": f"Bearer {config.api_key.get_secret_value()}"}
    return {"api-key": config.api_key.get_secret_value()}


def _direct_mimo_prompt(request: LLMRequest) -> str:
    stage_compatibility = ""
    stage_input_json = request.input_artifact.model_dump_json(indent=2)
    recovery_guidance = ""
    from researchassistant.contracts.research_selection import V2SourceSelectionInput
    from researchassistant.contracts.selection_view import (
        COMPACT_SELECTION_GUIDANCE,
        selection_model_view,
    )

    if (
        isinstance(request.input_artifact, V2SourceSelectionInput)
        and request.input_artifact.model_view_policy
    ):
        stage_input_json = selection_model_view(request.input_artifact).model_dump_json(
            exclude_none=True
        )
        recovery_guidance = COMPACT_SELECTION_GUIDANCE
    elif isinstance(request.input_artifact, V2ExtractionLLMInput):
        stage_input = request.input_artifact.model_dump(mode="json")
        # The complete snapshot stays local for exact quotation validation. Expose
        # the bounded numbered view once, including at the provider-native boundary.
        stage_input.pop("untrusted_source_text")
        stage_input["UNTRUSTED_SOURCE_TEXT"] = {
            "selectable_source_text": stage_input.pop("selectable_source_text")
        }
        stage_input_json = json.dumps(stage_input, indent=2, ensure_ascii=False)
        recovery_guidance = EXCERPT_GUIDANCE
    elif request.stage is LLMStage.ANALYST and isinstance(
        request.input_artifact, V2EvidenceAnalystLLMInput
    ):
        recovery_guidance = ANALYST_GUIDANCE
    elif request.stage is LLMStage.GAP_ANALYSIS and getattr(
        request.input_artifact, "assessed_source_findings", ()
    ):
        recovery_guidance = ASSESSED_FINDINGS_GUIDANCE
    elif request.stage is LLMStage.PLANNER and getattr(
        request.input_artifact, "saved_source_leads", ()
    ):
        recovery_guidance = SAVED_LEADS_GUIDANCE
    from researchassistant.contracts.v3_passages import NumberedInput

    if isinstance(request.input_artifact, NumberedInput):
        stage_input_json = request.input_artifact.model_dump_json()
    elif request.stage is LLMStage.EXTRACTOR:
        stage_compatibility = (
            "\n<DIRECT_MIMO_EXACT_QUOTE_COMPATIBILITY>\n"
            "Return selected_sentence_ranges only: an ordered JSON array of inclusive "
            "{start_sentence, end_sentence} objects that refer to the numbered source "
            "sentences in selectable_source_text. Do not return selected_segments, text, "
            "brackets, context sentences, quotation marks, ellipses, offsets, or paraphrases; "
            "the application assembles the exact source text deterministically.\n"
            "The selected_sentence_ranges array must never be empty. If one relevant sentence "
            "is too short, select a contiguous range of adjacent relevant sentences until the "
            "minimum is met; never return an empty array.\n"
            "Use at least 20 exact quoted words only when the quotation contains at least "
            "one digit and at least one recognized statistical marker: %, percent, rate, "
            "ratio, average, median, index, p-value, million, billion, growth, or decline. "
            "Marker matching uses whole word/token boundaries; incidental substrings do not "
            "count. Otherwise, use at least 30 exact quoted words. A digit without a marker "
            "and a marker without a digit both require 30 words. Preserve material "
            "qualifications and do not use unrelated padding. Return exact source text; never "
            "paraphrase, heal, expand, or invent context. Never repair a short quote. "
            "Claim-keyword matches are audit metadata, not a hard acceptance gate. Python "
            "validation is authoritative.\n"
            "</DIRECT_MIMO_EXACT_QUOTE_COMPATIBILITY>\n"
        )
    elif request.stage is LLMStage.ANALYST and request.requested_output_type is ScoreDecision:
        stage_compatibility = (
            "\n<DIRECT_MIMO_ANALYST_STANCE_COMPATIBILITY>\n"
            "The candidate stance is binding. Supporting evidence must support the defined "
            "claim. Opposing evidence must contradict, limit, or materially qualify the claim. "
            "If an opposing candidate instead supports the claim, assign claim_fit at most 1 "
            "and approved=false; apply the converse rule to a supporting candidate that only "
            "opposes the claim.\n"
            "ScoreDecision.approved is the Analyst routing decision for whether the candidate "
            "may proceed to drafting. It is not final factual approval; a separate Reviewer "
            "controls that later decision. It must be true exactly when evidence_quality >= 2, "
            "claim_fit >= 2. The application derives approved, ledger_score, and placement from "
            "the semantic scores. Claim Fit 2 is qualified-only; Claim Fit 3 is ordinary eligible "
            "evidence.\n"
            "</DIRECT_MIMO_ANALYST_STANCE_COMPATIBILITY>\n"
        )
    response_type = _semantic_response_type(request)
    schema_json = json.dumps(
        response_type.model_json_schema(),
        sort_keys=True,
        separators=(",", ":"),
    )
    return (
        f"{request.prompt.text.rstrip()}\n\n"
        f"{stage_compatibility}"
        f"{recovery_guidance + chr(10) if recovery_guidance else ''}"
        "<DIRECT_MIMO_SEMANTIC_OUTPUT_CONTRACT>\n"
        f"Requested Pydantic artifact: {response_type.__name__}\n"
        f"Return only one JSON object matching {response_type.__name__}.\n"
        "Return semantic judgments and text only. Never create IDs, timestamps, model names, "
        "prompt versions, provenance, scores derived by policy, or connective templates. "
        "When the schema accepts an existing ledger_claim_id, copy it exactly from the input; "
        "do not invent one. Extra fields are forbidden.\n"
        f"{schema_json}\n"
        "</DIRECT_MIMO_SEMANTIC_OUTPUT_CONTRACT>\n\n"
        "<APPLICATION_CONTROLLED_STAGE_INPUT>\n"
        f"{stage_input_json}\n"
        "</APPLICATION_CONTROLLED_STAGE_INPUT>"
    )


def _semantic_response_type(request: LLMRequest) -> type[BaseModel]:
    if request.stage is LLMStage.PLANNER and request.requested_output_type is PlannerOutput:
        return MimoPlannerResponse
    if request.stage is LLMStage.ANALYST and request.requested_output_type is ScoreDecision:
        return MimoScoreResponse
    if request.stage is LLMStage.ANALYST and request.requested_output_type is StatementDraft:
        return MimoStatementDraftResponse
    if request.stage is LLMStage.SYNTHESIZER and request.requested_output_type is SynthesisOutput:
        return MimoSynthesisResponse
    return request.requested_output_type


def _assemble_direct_mimo_output(
    request: LLMRequest,
    response: BaseModel,
    *,
    created_at: datetime,
) -> BaseModel:
    if isinstance(response, MimoPlannerResponse):
        return _assemble_planner(request, response, created_at)
    if isinstance(response, MimoScoreResponse):
        return _assemble_score(request, response, created_at)
    if isinstance(response, MimoStatementDraftResponse):
        return _assemble_statement_draft(request, response, created_at)
    if isinstance(response, MimoSynthesisResponse):
        return _assemble_synthesis(request, response, created_at)
    return request.requested_output_type.model_validate(response)


def _assemble_planner(
    request: LLMRequest,
    response: MimoPlannerResponse,
    created_at: datetime,
) -> PlannerOutput:
    planner_input = request.input_artifact
    if not isinstance(planner_input, PlannerLLMInput):
        raise TypeError("direct MiMo Planner assembly requires PlannerLLMInput")
    query_namespace = _planner_query_namespace(planner_input)
    claim = ClaimDefinition(
        run_id=request.run_id,
        created_at=created_at,
        **response.claim_definition.model_dump(),
    )
    ambiguities = [
        AmbiguityRecord(
            run_id=request.run_id,
            ambiguity_id=uuid5(
                NAMESPACE_URL,
                f"direct-mimo-planner::{request.run_id}::ambiguity::{index}",
            ),
            created_at=created_at,
            **item.model_dump(),
        )
        for index, item in enumerate(response.ambiguities, start=1)
    ]
    queries = [
        SearchQuery(
            run_id=request.run_id,
            query_id=uuid5(
                NAMESPACE_URL,
                f"direct-mimo-planner::{request.run_id}::{query_namespace}::query::{index}",
            ),
            created_at=created_at,
            **item.model_dump(),
        )
        for index, item in enumerate(response.search_queries, start=1)
    ]
    output = PlannerOutput(
        run_id=request.run_id,
        claim_definition=claim,
        ambiguities=ambiguities,
        search_queries=queries,
        planner_prompt_version=request.prompt.version,
        planner_model_name=request.model_alias.value,
        planned_at=created_at,
    )
    if request.prompt.version.startswith("mlp5-"):
        validate_planner_provider_selection(output, planner_input.research_controls)
        if planner_input.research_controls.research_mode.value != (
            "balanced" if any(query.stance is Stance.OPPOSING for query in queries) else "focused"
        ):
            raise ValueError("Planner query stances must match the requested research mode")
    return output


def _planner_query_namespace(planner_input: PlannerLLMInput) -> str:
    """Derive stable, distinct IDs for the initial and each targeted query set."""
    expansion = planner_input.portfolio_expansion
    if expansion is None:
        return "initial"
    attempted = "\x1f".join(expansion.attempted_queries)
    return f"targeted-{sha256(attempted.encode('utf-8')).hexdigest()}"


def _assemble_score(
    request: LLMRequest,
    response: MimoScoreResponse,
    created_at: datetime,
) -> ScoreDecision:
    artifact = request.input_artifact
    if not isinstance(artifact, AnalystLLMInput):
        raise TypeError("direct MiMo scoring requires AnalystLLMInput")
    eligible = _is_ledger_eligible(response.evidence_quality, response.claim_fit)
    return ScoreDecision(
        run_id=request.run_id,
        quote_block_id=artifact.candidate.quote_block_id,
        evidence_quality=response.evidence_quality,
        claim_fit=response.claim_fit,
        ledger_score=(
            _derive_ledger_score(response.evidence_quality, response.claim_fit)
            if eligible
            else None
        ),
        placement=(
            _expected_placement(response.evidence_quality, response.claim_fit) if eligible else None
        ),
        approved=eligible,
        rationale=response.rationale,
        analyst_prompt_version=request.prompt.version,
        analyst_model_name=request.model_alias.value,
        scored_at=created_at,
    )


def _assemble_statement_draft(
    request: LLMRequest,
    response: MimoStatementDraftResponse,
    created_at: datetime,
) -> StatementDraft:
    artifact = request.input_artifact
    if not isinstance(artifact, StatementDraftLLMInput):
        raise TypeError("direct MiMo drafting requires StatementDraftLLMInput")
    candidate = artifact.analyst_input.candidate
    return StatementDraft(
        run_id=request.run_id,
        statement_draft_id=uuid5(
            NAMESPACE_URL,
            f"phase9-draft::{candidate.quote_block_id}::{artifact.revision_number}",
        ),
        quote_block_id=candidate.quote_block_id,
        stance=candidate.stance,
        draft_statement=response.draft_statement,
        claim_fit=artifact.score_decision.claim_fit,
        analyst_prompt_version=request.prompt.version,
        analyst_model_name=request.model_alias.value,
        drafted_at=created_at,
    )


def _assemble_synthesis(
    request: LLMRequest,
    response: MimoSynthesisResponse,
    created_at: datetime,
) -> SynthesisOutput:
    artifact = request.input_artifact
    if isinstance(artifact, SynthesizerLLMInput):
        records = {record.ledger_claim_id: record for record in artifact.ledger_records}
        item_for_claim = _item_from_ledger
    elif isinstance(artifact, V2SynthesizerInput):
        records = {record.ledger_claim_id: record for record in artifact.approved_ledger_items}

        def item_for_claim(claim_id: UUID) -> SynthesisItem:
            record = records[claim_id]
            return SynthesisItem(
                connective_template_id=(
                    "partial_entailment"
                    if record.entailment.value == "Partial"
                    else "weak_entailment"
                    if record.entailment.value == "Weak"
                    else "scope_qualification"
                    if record.placement.value == "qualified_only"
                    else "supporting_evidence"
                    if record.stance is Stance.SUPPORTING
                    else "opposing_evidence"
                ),
                ledger_claim_id=record.ledger_claim_id,
                reviewer_approval_id=record.reviewer_approval_id,
                admission_method=record.admission_method,
                stance=record.stance,
                placement=record.placement,
                entailment=record.entailment,
                approved_factual_statement=record.approved_factual_statement,
            )
    else:
        raise TypeError("direct MiMo synthesis requires a supported typed synthesis input")
    selected = [claim_id for section in response.sections for claim_id in section.ledger_claim_ids]
    if len(selected) != len(set(selected)) or set(selected) != set(records):
        raise ValueError("synthesis must reference every input Ledger ID exactly once")
    sections = tuple(
        SynthesisSection(
            section_type=section.section_type,
            items=tuple(item_for_claim(claim_id) for claim_id in section.ledger_claim_ids),
        )
        for section in response.sections
    )
    return SynthesisOutput(
        run_id=request.run_id,
        synthesizer_prompt_version=request.prompt.version,
        synthesizer_model_name=request.model_alias.value,
        created_at=created_at,
        sections=sections,
    )


def _deadline_for(
    stage: LLMStage,
    config: MimoConfig | MimoRouteConfig | LunaConfig,
) -> float:
    return getattr(config.deadlines, f"{stage.value}_seconds")


def _json_object(response: httpx.Response, *, provider_label: str) -> dict[str, Any]:
    try:
        body = response.json()
    except (ValueError, RecursionError) as exc:
        raise _malformed(f"{provider_label} success response was not valid JSON") from exc
    if not isinstance(body, dict):
        raise _malformed(f"{provider_label} success response was not an object")
    return body


def _single_choice(body: dict[str, Any], *, provider_label: str) -> dict[str, Any]:
    choices = body.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise _malformed(f"{provider_label} response must contain exactly one choice")
    return choices[0]


def _usage(
    raw: Any,
    cap: ModelPriceCap,
    provider_label: str = "Xiaomi MiMo",
    *,
    cache_prices: CacheTokenPrices | None = None,
) -> ModelUsageMetadata:
    if not isinstance(raw, dict):
        raise MimoProviderError(
            MimoFailureCode.MALFORMED_USAGE,
            f"{provider_label} usage metadata was missing or malformed",
            retryable=False,
        )
    prompt = raw.get("prompt_tokens")
    completion = raw.get("completion_tokens")
    total = raw.get("total_tokens")
    if any(
        isinstance(item, bool) or not isinstance(item, int) or item < 0
        for item in (prompt, completion, total)
    ):
        raise MimoProviderError(
            MimoFailureCode.MALFORMED_USAGE,
            f"{provider_label} token usage fields were malformed",
            retryable=False,
        )
    if total != prompt + completion:
        raise MimoProviderError(
            MimoFailureCode.MALFORMED_USAGE,
            f"{provider_label} total token usage was inconsistent",
            retryable=False,
        )
    cached = _cached_prompt_tokens(raw, prompt)
    uncached = prompt - cached if cached is not None else None
    cost = cap.upper_bound(prompt, completion)
    writes = _cache_write_tokens(raw, uncached) if uncached is not None else None
    cost_basis = ModelUsageCostBasis.CONFIGURED_PRICE_CAP
    if cached is not None and cache_prices is not None:
        cost = cache_prices.estimate(
            prompt=prompt, cached=cached, output=completion, cache_writes=writes
        )
        cost_basis = (
            ModelUsageCostBasis.PUBLISHED_CACHE_PRICES_REPORTED_WRITES
            if writes is not None
            else ModelUsageCostBasis.PUBLISHED_CACHE_PRICES_ASSUMED_ALL_UNCACHED_WRITES
        )
    return ModelUsageMetadata(
        input_tokens=prompt,
        cached_input_tokens=cached,
        uncached_input_tokens=uncached,
        cache_write_tokens=writes,
        output_tokens=completion,
        total_tokens=total,
        cost_usd=cost,
        usage_cost_basis=cost_basis,
    )


def _cached_prompt_tokens(raw: dict[str, Any], prompt_tokens: int) -> int | None:
    details = raw.get("prompt_tokens_details")
    if not isinstance(details, dict):
        return None
    cached = details.get("cached_tokens")
    if isinstance(cached, bool) or not isinstance(cached, int) or not 0 <= cached <= prompt_tokens:
        return None
    return cached


def _cache_write_tokens(raw: dict[str, Any], uncached_tokens: int) -> int | None:
    details = raw.get("prompt_tokens_details")
    if not isinstance(details, dict):
        return None
    writes = details.get("cache_write_tokens")
    if (
        isinstance(writes, bool)
        or not isinstance(writes, int)
        or not 0 <= writes <= uncached_tokens
    ):
        return None
    return writes


def _http_error(response: httpx.Response, *, provider_label: str) -> MimoProviderError:
    status = response.status_code
    request_id = _safe_request_id(response.headers.get("x-request-id"))
    diagnostic = f"HTTP {status}"
    if request_id is not None:
        diagnostic += f", request_id={request_id}"
    if status == 401:
        return MimoProviderError(
            MimoFailureCode.AUTHENTICATION,
            f"{provider_label} authentication failed ({diagnostic})",
            retryable=False,
            http_status=status,
            request_id=request_id,
        )
    if status == 403:
        return MimoProviderError(
            MimoFailureCode.AUTHENTICATION,
            f"{provider_label} request was forbidden ({diagnostic})",
            retryable=False,
            http_status=status,
            request_id=request_id,
        )
    if status == 408:
        return MimoProviderError(
            MimoFailureCode.TIMEOUT,
            f"{provider_label} request timed out",
            retryable=True,
        )
    if status == 429:
        return MimoProviderError(
            MimoFailureCode.RATE_LIMIT,
            f"{provider_label} rate limit was reached",
            retryable=True,
            http_status=status,
            capacity_overload=_explicit_overload(response),
            retry_after_seconds=_retry_after_seconds(response),
        )
    if 500 <= status < 600:
        return MimoProviderError(
            MimoFailureCode.TRANSIENT_OUTAGE,
            f"{provider_label} transient outage",
            retryable=True,
            http_status=status,
            capacity_overload=_explicit_overload(response),
            retry_after_seconds=_retry_after_seconds(response),
        )
    return MimoProviderError(
        MimoFailureCode.PERMANENT_FAILURE,
        f"{provider_label} request failed permanently",
        retryable=False,
    )


def _provider_label(config: MimoConfig | MimoRouteConfig | LunaConfig) -> str:
    if isinstance(config, LunaConfig):
        return "OpenAI" if config.provider_name == "openai" else "Luna"
    return "Xiaomi MiMo"


def _malformed(message: str) -> MimoProviderError:
    return MimoProviderError(
        MimoFailureCode.MALFORMED_RESPONSE,
        message,
        retryable=True,
    )


def _optional_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _safe_request_id(value: Any) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        return None
    return value if re.fullmatch(r"[A-Za-z0-9._:-]+", value) else None


def _schema_diagnostics(exc: ValidationError) -> str:
    diagnostics: list[str] = []
    errors = exc.errors(include_url=False, include_input=False)
    for error in errors[:8]:
        error_type = str(error.get("type") or "validation_error")
        if not re.fullmatch(r"[a-z0-9_]{1,64}", error_type):
            error_type = "validation_error"
        location = _redacted_error_location(error.get("loc"), error_type)
        diagnostics.append(f"{location}:{error_type}")
    if len(errors) > len(diagnostics):
        diagnostics.append(f"+{len(errors) - len(diagnostics)}_more")
    summary = ", ".join(diagnostics) or "validation_error"
    return summary[:400]


def _redacted_error_location(raw: Any, error_type: str) -> str:
    if error_type == "extra_forbidden":
        return "<extra>"
    if not isinstance(raw, tuple):
        return "<root>"
    segments: list[str] = []
    for segment in raw:
        if isinstance(segment, int) and not isinstance(segment, bool):
            segments.append(f"[{segment}]")
        elif isinstance(segment, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", segment):
            segments.append(segment)
        else:
            segments.append("<field>")
    return ".".join(segments) if segments else "<root>"


def _retry_after_seconds(response: httpx.Response) -> float | None:
    from researchassistant.providers.run_scheduler import retry_after_delay

    return retry_after_delay(response.headers.get("retry-after"))


def _explicit_overload(response: httpx.Response) -> bool:
    from researchassistant.providers.run_scheduler import explicit_overload_response

    return explicit_overload_response(response)
