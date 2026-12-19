"""Build Scout input for linked works without inventing a search query.

The caller must durably freeze the resulting request and obtain the ordinary
Scout budget before dispatch. This module does not provide dispatch authority.
"""

from researchassistant.agents.v2_discovery import _scout_request
from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_discovery import ScoutWork, scout_request
from researchassistant.contracts.research_directions import ResearchDirections
from researchassistant.contracts.research_discovery import (
    ScoutCandidate,
    V2ScoutRequest,
)
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_common import IncompatibleRun, fingerprint
from researchassistant.contracts.v3_discovery import LinkedDiscoveryPlan
from researchassistant.contracts.v3_pursuit import Pursuit
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.v3_admission import RunBudget, ServiceResult
from researchassistant.providers.v3_budget import Work
from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
from researchassistant.storage import v3_transactions as journal


def linked_scout_input(
    action: Action,
    directions: ResearchDirections,
    claim: str,
    candidates: tuple[ScoutCandidate, ...],
    gaps: tuple[str, ...] = (),
) -> V2ScoutRequest:
    """Build the same metadata-only input used for ordinary Scout batches."""
    if action.kind not in {"citation", "trace"} or action.parent_id is None:
        raise ValueError("linked Scout input requires a citation or trace action")
    if not 1 <= len(candidates) <= 6:
        raise ValueError("linked Scout batches contain one to six candidates")
    if any(candidate.direction != action.direction for candidate in candidates):
        raise ValueError("linked candidates must retain their action direction")
    if len(gaps) > 6:
        raise ValueError("too many Scout gaps")
    return _scout_request(action.run.run_id, directions, 1, candidates, claim, gaps)


def prepare_link_scout(budget: RunBudget, pursuit: Pursuit) -> ScoutWork:
    """Freeze linked metadata before permitting the common Scout worker to run."""
    state = journal.read_checkpoint(budget.path, budget.run.run_id)
    action = pursuit.action
    if (
        pursuit not in state.pursuits
        or pursuit.status != "accepted"
        or not action
        or action not in state.history.actions
        or action.run != budget.run.ref
        or not pursuit.target.location
    ):
        raise IncompatibleRun("unowned linked action")
    candidates = (
        ScoutCandidate(
            item_id=action.action_id,
            direction=action.direction,
            source_url=pursuit.target.location,
            title=pursuit.target.title,
            doi=pursuit.target.doi,
        ),
    )
    gaps_by_id = {g.gap_id: g.unsupported_component for g in state.history.gaps}
    gaps = tuple(gaps_by_id[key] for key in action.proposal.gap_ids[:6])
    data = linked_scout_input(
        action, budget.run.settings.directions, budget.run.raw_claim, candidates, gaps
    )
    request = scout_request(budget, data)
    work = budget.model_work(
        request,
        owner=action.action_id,
        round_number=action.round_number,
        index=0,
        size=len(candidates),
    )
    plan = LinkedDiscoveryPlan(
        run=action.run,
        owner=action.action_id,
        round_number=action.round_number,
        input_sha256=fingerprint(data),
        batches=(tuple(candidate.item_id for candidate in candidates),),
        request_hashes=(work.bound.request_sha256,),
    )
    prior = next((p for p in state.linked if p.owner == action.action_id), None)
    if prior and prior != plan:
        raise IncompatibleRun("changed linked Scout input")
    if not prior:
        journal.append(budget.path, budget.run, plan, budget.clock())
    return ScoutWork(plan, (request,))


def capture_link(
    budget: RunBudget,
    pursuit: Pursuit,
    work: Work,
    adapter: WigoloAcquisitionAdapter,
    request: ScrapeRequest,
    *,
    fallback: V3FirecrawlAdapter | None = None,
) -> ServiceResult:
    """Only a settled Scout retrieve decision can authorize linked capture."""
    state = journal.read_checkpoint(budget.path, budget.run.run_id)
    action = pursuit.action
    if (
        pursuit not in state.pursuits
        or pursuit.status != "accepted"
        or not action
        or request.url != pursuit.target.location
        or work.owner != action.action_id
        or work.round_number != action.round_number
        or work.index != 0
    ):
        raise ValueError("unowned linked capture")
    return capture_source(budget, work, adapter, request, fallback=fallback)
