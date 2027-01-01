"""Evidence of authority, physical settlement, parser result and target membership."""

from __future__ import annotations

from typing import TYPE_CHECKING

from researchassistant.contracts.v3_evidence import Admission
from researchassistant.contracts.v3_lookup import LookupIntent, LookupSkip, ParsedLookup
from researchassistant.contracts.v3_pursuit import Pursuit
from researchassistant.providers.v3_citations import lookup_work, receipt, storage_allowed

if TYPE_CHECKING:
    from researchassistant.storage.v3_checkpoint import Replay


def validate_lookup(r: Replay, event: LookupIntent | LookupSkip | ParsedLookup | Pursuit) -> None:
    if isinstance(event, Pursuit):
        if event.lookup_id:
            parsed = r.events.get("parsed/" + event.lookup_id)
            if not isinstance(parsed, ParsedLookup):
                raise ValueError("missing parsed lookup")
            origin = r.events.get("parsed/" + parsed.intent.via) if parsed.intent.via else parsed
            if (
                not isinstance(origin, ParsedLookup)
                or parsed.intent.parent != event.parent
                or event.target not in parsed.targets
                or event.relation
                != (
                    "original"
                    if origin.intent.lookup.relation == "exact"
                    else origin.intent.lookup.relation
                )
            ):
                raise ValueError("unowned citation result")
        return
    if isinstance(event, ParsedLookup):
        intent = event.intent
        start = r.budget.by_work.get(lookup_work(intent).key)
        finish = r.budget.finishes.get(start.physical_id) if start else None
        if (
            intent != r.events.get("lookup/" + str(intent.owner))
            or not finish
            or not finish.result_json
            or finish.state not in ("completed", "failed")
            or receipt(intent, finish.result_json) != event
        ):
            raise ValueError("invalid citation replay")
        return
    a = r.assigned.get(event.parent.source_id)
    if not a or a.source != event.parent:
        raise ValueError("unowned lookup")
    if isinstance(event, LookupSkip):
        if event.status == "accepted":
            raise ValueError("wrong lookup outcome")
        if event.status == "alias_conflict":
            from researchassistant.storage.v3_pursuits import AliasConflict

            if not event.target or not any(
                isinstance(p, Pursuit)
                and p.parent == event.parent
                and p.target == event.target
                and p.status == "missing_identity"
                for p in r.events.values()
            ):
                raise ValueError("unowned conflicting lookup target")
            try:
                r.visits.resolve(event.target)
            except AliasConflict:
                pass
            else:
                raise ValueError("lookup target has no alias conflict")
        elif event.target is not None:
            raise ValueError("unexpected lookup skip target")
        return
    q = event.lookup
    settings = r.identity.settings
    if event.via:
        origin = r.events.get("parsed/" + event.via)
        if (
            q.relation != "exact"
            or not isinstance(origin, ParsedLookup)
            or origin.intent.parent != event.parent
            or origin.intent.lookup.relation == "exact"
            or q.seed not in origin.targets
            or q.seed.location
        ):
            raise ValueError("unowned resolution")
    if (
        "Stopping" in r.events
        or event.round_number != a.round_number
        or not storage_allowed(settings, q.provider)
        or f"settled/{a.round_number}" in r.events
        or q.relation == "exact"
        and not event.via
        and not settings.expansion_permissions.original_source_tracing_enabled
    ):
        raise ValueError("unauthorized citation intent")
    r.budget.validate(lookup_work(event))
    parent = r.visits.aliases["source:" + str(a.source.source_id)]
    if r.visits.depth[parent] > 0:
        raise ValueError("automatic lookup depth")
    if q.relation == "exact" and not event.via:
        pointers = [
            p.literal
            for c in getattr(r.extracted.get(a.source.source_id), "candidates", ())
            for p in c.pointers
        ]
        # Bibliographic text is never taken from the claim, notes or gap descriptions.
        if q.seed.doi:
            if q.seed.openalex or not any(
                v.casefold() in {q.seed.doi, "https://doi.org/" + q.seed.doi, "doi:" + q.seed.doi}
                for v in pointers
            ):
                raise ValueError("unattributed exact identifier")
        elif not (
            q.seed.title
            and q.seed.title in pointers
            and q.seed.first_author
            and q.seed.year
            and any(
                q.seed.title in p.text
                and q.seed.first_author in p.text
                and str(q.seed.year) in p.text
                for p in a.selected
            )
        ):
            raise ValueError("unattributed bibliography")
    if q.relation != "exact":
        exact_ids = [i for i in q.seed.aliases if not i.startswith("url:")]
        if not exact_ids or any(r.visits.aliases.get(i) != parent for i in exact_ids):
            raise ValueError("provider identifier does not belong to the seed")
        local = any(
            isinstance(p, Pursuit)
            and p.parent == event.parent
            and p.relation == "cited"
            and p.debit
            for p in r.events.values()
        )
        if not local and not any(
            i.assessment.axes.evidence_quality >= 4 and i.assessment.axes.relevance >= 4
            for s in r.settled.values()
            if s.group.source == a.source
            for i in s.items
            if isinstance(i, Admission)
        ):
            raise ValueError("source not nominated for citation lookup")
        if parent not in r.visits.seeds and len(r.visits.seeds) >= 6:
            raise ValueError("citation seed limit")
        r.visits.seeds.add(parent)
