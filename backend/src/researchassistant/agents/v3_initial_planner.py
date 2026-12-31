"""V3 initial planner prompt and independent proposal assembly."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from researchassistant.agents.v2_coverage import claim_component_focus
from researchassistant.common.resources import prompt_resource
from researchassistant.contracts.discovery_v2 import (
    SearchMode,
    V2ConceptGroup,
    V2DiscoveryPolicy,
    V3CompiledQueryAction,
    V3ConceptualQuery,
    discovery_id,
)
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.query_compiler import (
    V3_QUERY_COMPILER_ID,
    compile_query,
    conceptual_signature,
)
from researchassistant.contracts.query_planning import V2InitialPlannerConceptsOutput
from researchassistant.contracts.research_coverage import V2ClaimCoverageFocus
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.research_planning import (
    V2InitialPlannerInput,
    V2InitialPlannerSearchLane,
    V2ScopeInterpretation,
)
from researchassistant.contracts.v3_common import IncompatibleRun, V3Model
from researchassistant.providers.llm import LLMStage, PromptTemplate, load_prompt_file


class PlannerInput(V3Model):
    policy_identity: Literal["v3-direct-search-v1"] = "v3-direct-search-v1"
    run_id: UUID
    raw_claim: str
    directions: ResearchDirections
    discovery_providers: tuple[DiscoveryProvider, ...]
    search_lanes: tuple[V2InitialPlannerSearchLane, ...]

    @classmethod
    def from_lanes(cls, data: V2InitialPlannerInput) -> "PlannerInput":
        # Reuse the validated provider slots without asking for a mechanism investigation.
        labels = {
            "mechanism": "author_terminology",
            "analysis": "direct_comparison",
            "institutional_coverage": "author_terminology",
        }
        return cls(
            run_id=data.run_id,
            raw_claim=data.raw_claim,
            directions=data.directions,
            discovery_providers=data.discovery_providers,
            search_lanes=tuple(
                lane.model_copy(update={"strategy": labels.get(lane.strategy, lane.strategy)})
                for lane in data.search_lanes
            ),
        )


def load_v3_initial_planner_prompt() -> PromptTemplate:
    return load_prompt_file(
        prompt_resource("v3_initial_planner_v1.md"), expected_stage=LLMStage.PLANNER
    )


@dataclass(frozen=True)
class V3InitialPlan:
    scope_interpretations: tuple[V2ScopeInterpretation, ...]
    claim_coverage_focus: tuple[V2ClaimCoverageFocus, ...]
    searches: tuple[V3CompiledQueryAction, ...]


def assemble_v3_initial_plan(
    *,
    planner_input: PlannerInput,
    response: V2InitialPlannerConceptsOutput,
    query_modes: Mapping[DiscoveryProvider, SearchMode],
    discovery_policy: V2DiscoveryPolicy,
) -> V3InitialPlan:
    """Compile each assigned lane independently; keep valid distinct siblings."""
    if not response.scope_interpretations:
        raise ValueError("planner must describe direct evidence and a near miss")
    if any(
        len(item.description) > 500 or len(item.impact) > 500
        for item in response.scope_interpretations
    ):
        raise ValueError("planner scope descriptions and impacts must be at most 500 characters")
    if len(response.queries) != len(planner_input.search_lanes):
        raise ValueError("planner must return one query per supplied lane")
    actions: list[V3CompiledQueryAction] = []
    seen_text: set[tuple[object, ...]] = set()
    seen_concepts: set[tuple[object, ...]] = set()
    for lane, concepts in zip(planner_input.search_lanes, response.queries, strict=True):
        identity = f"round-1/{lane.direction.value}/{lane.provider.value}/{lane.strategy}"
        try:
            query = V3ConceptualQuery(
                run_id=planner_input.run_id,
                artifact_id=discovery_id(planner_input.run_id, "V3ConceptualQuery", identity),
                identity_key=identity,
                required_concepts=tuple(
                    V2ConceptGroup(concept=g.concept, synonyms=g.aliases)
                    for g in concepts.required_concepts
                ),
                methods=concepts.methods,
                outcomes=concepts.outcomes,
                purpose=concepts.purpose,
                direction=lane.direction,
                provider=lane.provider,
                round_number=1,
            )
            action = compile_query(
                query,
                mode=query_modes.get(lane.provider),
                requested_depth=discovery_policy.metadata_depth,
                policy=discovery_policy,
                _compiler_version=V3_QUERY_COMPILER_ID,
            )
            text_key = (
                lane.direction,
                lane.provider,
                " ".join(action.query_text.split()).casefold(),
            )
            concept_key = (lane.direction, lane.provider, conceptual_signature(query, action.mode))
        except IncompatibleRun:
            raise
        except ValueError:
            continue
        if text_key in seen_text or concept_key in seen_concepts:
            continue
        seen_text.add(text_key)
        seen_concepts.add(concept_key)
        actions.append(action)
    if not actions:
        raise ValueError("no executable initial search proposals")
    return V3InitialPlan(
        scope_interpretations=response.scope_interpretations,
        claim_coverage_focus=claim_component_focus(
            planner_input.raw_claim, response.claim_coverage_focus, require_exact_components=True
        ),
        searches=tuple(actions),
    )
