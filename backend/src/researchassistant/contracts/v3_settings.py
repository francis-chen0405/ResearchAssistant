"""Frozen, secret-free executable inputs for a fresh V3 run."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from researchassistant.contracts.model_contracts import ResearchControls
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.v3_common import Digest, Text, V3Model, digest
from researchassistant.contracts.v3_rounds import V3RoundLimits


class V3NamedIdentity(V3Model):
    """Version plus content digest, for an executable or immutable resource."""

    name: Text
    version: Text
    sha256: Digest


class V3Setting(V3Model):
    """A named, typed scalar parameter; names are unique within their category."""

    name: Text
    value: str | int | float | bool


class V3ProviderPermission(V3Model):
    provider: Text
    enabled: bool
    mode: Text
    request_limit: Annotated[int, Field(ge=0)]
    configuration: V3NamedIdentity


class V3ExpansionPermissions(V3Model):
    seed_expansion_enabled: bool
    citation_enabled: bool
    original_source_tracing_enabled: bool
    citation_providers: tuple[Text, ...]

    @model_validator(mode="after")
    def validate_providers(self) -> V3ExpansionPermissions:
        if self.citation_providers != tuple(sorted(set(self.citation_providers))):
            raise ValueError("citation providers must be unique and sorted")
        if not self.seed_expansion_enabled and (
            self.citation_enabled or self.original_source_tracing_enabled
        ):
            raise ValueError("expansion is disabled")
        if self.citation_providers and not self.citation_enabled:
            raise ValueError("disabled citation expansion cannot enable providers")
        return self


class V3LocalRetrieval(V3Model):
    bm25_enabled: bool
    embedding_enabled: bool
    tokenizer: V3NamedIdentity | None
    embedding_model: V3NamedIdentity | None
    embedding_weights: V3NamedIdentity | None

    @model_validator(mode="after")
    def validate_resources(self) -> V3LocalRetrieval:
        if (self.bm25_enabled or self.embedding_enabled) and self.tokenizer is None:
            raise ValueError("enabled retrieval requires a tokenizer identity")
        if self.embedding_enabled and (
            self.embedding_model is None or self.embedding_weights is None
        ):
            raise ValueError("enabled embedding retrieval requires model and weights identities")
        return self


class V3ProviderBudget(V3Model):
    provider: Text
    max_cost_usd: Annotated[Decimal, Field(ge=0)]
    max_requests: Annotated[int, Field(ge=0)]


class V3BudgetCeilings(V3Model):
    max_model_cost_usd: Annotated[Decimal, Field(gt=0, le=Decimal("20"))]
    provider_budgets: tuple[V3ProviderBudget, ...]
    acquisition_budgets: tuple[V3ProviderBudget, ...]

    @model_validator(mode="after")
    def validate_provider_order(self) -> V3BudgetCeilings:
        for budgets in (self.provider_budgets, self.acquisition_budgets):
            names = tuple(item.provider for item in budgets)
            if names != tuple(sorted(set(names))):
                raise ValueError("provider budgets must be unique and sorted")
        return self


class V3StageRoute(V3Model):
    stage: Literal[
        "planner",
        "scout",
        "research_director",
        "search_agent",
        "source_selection",
        "extractor",
        "analyst",
        "synthesizer",
        "reviewer",
    ]
    choice: Text
    provider: Text
    adapter: Text
    model: Text
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None
    fixed_thinking: bool
    completion_tokens: Annotated[int, Field(ge=1)]
    route_sha256: Digest
    pricing_sha256: Digest

    @model_validator(mode="after")
    def validate_thinking(self) -> V3StageRoute:
        if self.fixed_thinking == (self.effort is not None):
            raise ValueError("specify either a reasoning effort or fixed thinking")
        if self.fixed_thinking:
            if self.model not in {"mimo-v2.6-pro", "mimo-v2.6-flash"} or self.choice != self.model:
                raise ValueError("unknown fixed-thinking V3 model")
        elif (
            self.model not in {"gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.3-astra"}
            or self.choice != f"{self.model}-{self.effort}"
        ):
            raise ValueError("unknown V3 model and effort")
        return self


class V3Settings(V3Model):
    """Execution inputs explicitly assembled by the run owner, never secrets."""

    directions: ResearchDirections
    providers: tuple[V3ProviderPermission, ...] = Field(min_length=1)
    expansion_permissions: V3ExpansionPermissions
    local_retrieval: V3LocalRetrieval
    routes: tuple[V3StageRoute, ...] = Field(min_length=7, max_length=9)
    routing_fingerprint: Digest
    controls_fingerprint: Digest
    # Earlier journals stored only a digest. Never invent missing resume choices.
    product_controls_json: str | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def product_controls(self) -> ResearchControls | None:
        if self.product_controls_json is None:
            return None
        return ResearchControls.model_validate_json(self.product_controls_json)

    compiler: V3NamedIdentity
    prompts: tuple[V3NamedIdentity, ...] = Field(min_length=1)
    schemas: tuple[V3NamedIdentity, ...] = Field(min_length=1)
    code_resources: tuple[V3NamedIdentity, ...] = Field(min_length=1)
    ranking: tuple[V3Setting, ...] = Field(min_length=1)
    thresholds: tuple[V3Setting, ...] = Field(min_length=1)
    budgets: V3BudgetCeilings
    round_limits: V3RoundLimits

    @property
    def admission_policy(self) -> Literal["front_matter_v1", "context_v2"] | None:
        names = {prompt.name for prompt in self.prompts}
        if "v3_analysis_v4.md" in names:
            return "context_v2"
        return "front_matter_v1" if "v3_findings_v3.md" in names else None

    @model_validator(mode="after")
    def unique_and_canonical(self) -> V3Settings:
        controls = self.product_controls
        if controls is not None:
            canonical = controls.canonical_json()
            if (
                canonical != self.product_controls_json
                or digest(canonical) != self.controls_fingerprint
            ):
                raise ValueError("saved controls differ from execution identity")
        for values, field in (
            (self.providers, "provider"),
            (self.routes, "stage"),
            (self.prompts, "name"),
            (self.schemas, "name"),
            (self.code_resources, "name"),
            (self.ranking, "name"),
            (self.thresholds, "name"),
        ):
            keys = [getattr(item, field) for item in values]
            if keys != sorted(set(keys)):
                raise ValueError(f"{field} values must be unique and sorted")
        enabled = {p.provider: p.request_limit for p in self.providers if p.enabled}
        # Shared discovery/citation services have one common provider ceiling.
        budgets = {b.provider: b.max_requests for b in self.budgets.provider_budgets}
        allowed = set(enabled).union(self.expansion_permissions.citation_providers)
        if (
            not enabled
            or allowed != budgets.keys()
            or any(budgets[name] != limit for name, limit in enabled.items())
        ):
            raise ValueError("provider permissions and budgets disagree")
        base_stages = {
            "planner",
            "scout",
            "research_director",
            "search_agent",
            "source_selection",
            "extractor",
            "analyst",
        }
        if {route.stage for route in self.routes} not in (
            base_stages,
            base_stages | {"synthesizer", "reviewer"},
        ):
            raise ValueError("active stages or both final review stages are missing")
        return self
