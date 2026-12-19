"""Offline first-call reservation check before a desktop worker is created."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from researchassistant.agents.v2_initial_planner import load_initial_planner_prompt
from researchassistant.api.live_contracts import LiveRunRequest
from researchassistant.contracts.models import (
    V2InitialPlannerInput,
    V2InitialPlannerPolicy,
)
from researchassistant.contracts.query_planning import V2InitialPlannerConceptsOutput
from researchassistant.providers.llm import (
    V2_LLM_ROUTING,
    LLMRequest,
    LLMStage,
    render_stage_prompt,
)
from researchassistant.providers.mimo import _direct_mimo_prompt, v3_input_tokens
from researchassistant.providers.model_choices import (
    CONFIGURABLE_PROFILE_ID,
    V3StageModelSelections,
    v3_option_for,
)
from researchassistant.providers.model_profiles import profile_environment
from researchassistant.providers.pricing import conservative_token_estimate
from researchassistant.providers.v2_budget import V2RunCeilings, v3_stage_checks
from researchassistant.providers.v2_routing import V2ModelReservation, V2RoutingConfig
from researchassistant.research.product_discovery import resolve_product_discovery


def check_start_reservation(
    request: LiveRunRequest, environment: Mapping[str, str]
) -> V2ModelReservation:
    routing = V2RoutingConfig.from_environment(
        profile_environment(
            environment,
            request.model_profile,
            stage_models=(
                request.stage_models if request.model_profile == CONFIGURABLE_PROFILE_ID else None
            ),
        ),
        repository_revision="preflight",
        stage_models=(
            request.stage_models if request.model_profile == CONFIGURABLE_PROFILE_ID else None
        ),
    )
    physical_request = _planner_request(request, routing)
    rendered = physical_request.rendered_prompt
    reservation = routing.preflight().reserve(
        LLMStage.PLANNER,
        max(
            conservative_token_estimate(rendered),
            conservative_token_estimate(_direct_mimo_prompt(physical_request)),
        ),
    )
    if reservation.reserved_tokens > request.max_tokens:
        raise ValueError(
            "The token limit cannot reserve the initial planning call. Increase it in Settings."
        )
    if reservation.reserved_cost_usd > request.max_cost_usd:
        raise ValueError(
            "The model budget cannot reserve the initial planning call. "
            "Increase the budget or shorten the question."
        )
    return reservation


def _planner_request(request: LiveRunRequest, routing: V2RoutingConfig) -> LLMRequest:
    providers = request.research_controls.discovery_providers
    resolve_product_discovery(request.research_controls, providers)
    artifact = V2InitialPlannerInput(
        run_id=request.run_id or UUID(int=0),
        raw_claim=request.raw_claim,
        directions=request.directions,
        discovery_providers=providers,
        search_lanes=V2InitialPlannerPolicy().search_lanes(
            request.directions,
            providers,
            expanded_web=isinstance(routing.stage_models, V3StageModelSelections),
        ),
    )
    prompt = load_initial_planner_prompt()
    rendered = render_stage_prompt(prompt, artifact, V2InitialPlannerConceptsOutput)
    return LLMRequest(
        run_id=artifact.run_id,
        stage=LLMStage.PLANNER,
        prompt=prompt,
        rendered_prompt=rendered,
        input_artifact=artifact,
        input_artifact_ids=(artifact.run_id,),
        requested_output_type=V2InitialPlannerConceptsOutput,
        model_alias=routing.preflight().for_stage(LLMStage.PLANNER).logical_alias,
        generation=V2_LLM_ROUTING.for_stage(LLMStage.PLANNER).generation,
    )


def check_v3_start_reservation(
    request: LiveRunRequest, environment: Mapping[str, str], selections: V3StageModelSelections
) -> V2ModelReservation:
    """Check the rendered Planner and the minimum exposure of every configured stage."""
    ceilings = V2RunCeilings(
        max_total_tokens=request.max_tokens,
        max_total_cost_usd=request.max_cost_usd,
        max_physical_calls=request.max_llm_calls,
    )
    for check in v3_stage_checks(selections, ceilings, environment):
        if check.status == "blocked":
            raise ValueError(check.message)
    routing = V2RoutingConfig.from_environment(
        environment, repository_revision="preflight", stage_models=selections
    )
    planner = _planner_request(request, routing)
    option = v3_option_for(selections.planner)
    tokens = max(
        conservative_token_estimate(planner.rendered_prompt),
        v3_input_tokens(planner, routing.configuration_for_stage(LLMStage.PLANNER).config, option),
    )
    first = v3_stage_checks(selections, ceilings, environment, planner_input_tokens=tokens)[0]
    if first.status == "blocked":
        raise ValueError(first.message)
    return routing.preflight().reserve(LLMStage.PLANNER, tokens)
