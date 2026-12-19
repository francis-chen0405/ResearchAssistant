"""Route owned citation and original-source pursuits through the common source flow."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

import httpx

from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_lookup import Method
from researchassistant.contracts.v3_pursuit import Lead, Pursuit
from researchassistant.contracts.v3_transition import ExpansionGrant, RoundSettled, Stopping

if TYPE_CHECKING:
    from researchassistant.research.v3_coordinator import RoundCoordinator


class LinkedSources(Protocol):
    def process_link(self, pursuit: Pursuit) -> tuple[UUID, ...]: ...


def _drain(
    sources: LinkedSources, pursuits: tuple[Pursuit, ...] | list[Pursuit]
) -> tuple[UUID, ...]:
    seen: set[UUID] = set()
    result: list[UUID] = []
    for pursuit in pursuits:
        action = pursuit.action
        if pursuit.status != "accepted" or action is None or action.action_id in seen:
            continue
        seen.add(action.action_id)
        result.extend(sources.process_link(pursuit))
    return tuple(dict.fromkeys(result))


def pursue(
    owner: "RoundCoordinator",
    sources: LinkedSources,
    parent: SourceRef,
    credentials: Mapping[str, str],
    *,
    relation: Method | None = None,
    extension: Lead | None = None,
) -> tuple[UUID, ...]:
    """Investigate local references and optionally expand one graph relation.

    The coordinator owns visit decisions and any Director extension. The source
    worker owns Scout, capture, analysis and action completion. No transport or
    additional reservation is created by this adapter.
    """
    if relation == "exact":
        raise ValueError("exact tracing requires an owned original pointer")
    if extension is not None and extension.parent != parent:
        raise ValueError("extension belongs to a different source")
    pursuits = list(owner.investigate(parent.source_id))
    if relation is not None:
        pursuits.extend(owner.expand(parent, relation, credentials).result())
    if extension is not None:
        pursuits.append(owner.register_link(extension))
    # Include prior decisions so an interrupted worker can replay its frozen plan.
    pursuits.extend(p for p in owner.director.checkpoint().pursuits if p.parent == parent)
    return _drain(sources, pursuits)


def pursue_sources(
    owner: "RoundCoordinator",
    sources: LinkedSources,
    source_ids: tuple[UUID, ...],
    credentials: Mapping[str, str],
    *,
    graph_client: httpx.Client | None = None,
) -> tuple[UUID, ...]:
    """Process the local and permitted graph frontier before closing its parent page.

    Only settled sources are nominated, in caller order. A child can be screened
    for an explicit Director extension but cannot create another automatic
    generation; the same journal enforces all visits, depth and quota decisions.
    """
    pending = list(dict.fromkeys(source_ids))
    seen: set[UUID] = set()
    result: list[UUID] = []
    while pending:
        source_id = pending.pop(0)
        if source_id in seen:
            continue
        seen.add(source_id)
        cp = owner.director.checkpoint()
        if source_id not in cp.completed_sources:
            raise ValueError("citation nomination requires a settled source")
        assignment = next(a for a in cp.assignments if a.source.source_id == source_id)
        parent = assignment.source
        permissions = cp.identity.settings.expansion_permissions
        settled = {e.progress.round_number for e in cp.rounds if isinstance(e, RoundSettled)}
        if assignment.round_number in settled:
            # A repeated source origin in a later page may return a historical
            # assignment from the same run. Never open work in a closed round.
            continue
        owned = tuple(p for p in cp.pursuits if p.parent == parent)
        stopping = any(isinstance(e, Stopping) for e in cp.rounds)
        if not stopping and (
            permissions.citation_enabled or permissions.original_source_tracing_enabled
        ):
            owner.investigate(source_id)
            origin = next(a for a in cp.history.actions if a.action_id == assignment.origin_ids[0])
            if origin.kind == "search" and permissions.citation_providers:
                # Direct local references first; then one eligible method at a
                # time. The lookup dispatcher selects the provider and reuses
                # its receipt. Never fan out across providers.
                for relation in ("cited", "citing", "related"):
                    if any(isinstance(e, Stopping) for e in owner.director.checkpoint().rounds):
                        break
                    owner.expand(parent, relation, credentials, client=graph_client).result()
                    if owner.director.checkpoint().budget.unresolved:
                        # No further dispatch after an uncertain lookup.
                        return tuple(dict.fromkeys(result))
            owned = tuple(p for p in owner.director.checkpoint().pursuits if p.parent == parent)
        if any(f.state == "unknown" for f in owner.director.checkpoint().budget.finishes):
            return tuple(dict.fromkeys(result))
        children = _drain(sources, owned)
        result.extend(children)
        pending.extend(children)
    return tuple(dict.fromkeys(result))


def consume_extension(owner: "RoundCoordinator", sources: LinkedSources) -> tuple[UUID, ...]:
    """Execute one current explicit Director grant before its round is closed."""
    cp = owner.director.checkpoint()
    if any(isinstance(e, Stopping) for e in cp.rounds):
        return ()
    grant = next((e for e in cp.rounds if isinstance(e, ExpansionGrant)), None)
    if grant:
        # A grant and linked action were recorded together. Resume the action
        # rather than requesting another grant after an interruption.
        existing = next(p for p in cp.pursuits if p.grant == grant.review_id)
        return _drain(sources, (existing,))
    auth = owner.director.current(cp)
    if not auth or not auth.decision.extension or not auth.decision.override_id:
        return ()
    prior = next(
        (
            p
            for p in cp.pursuits
            if p.lead.key == auth.decision.override_id and p.status in {"depth", "quota"}
        ),
        None,
    )
    if prior is None:
        raise ValueError("Director extension has no frozen candidate")
    return _drain(sources, (owner.register_link(prior.lead),))
