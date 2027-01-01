"""Reconstruct historical V3 publications using their original release policy."""

import json

from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.contracts.v3_director import ReviewIntent, ReviewResult
from researchassistant.contracts.v3_evidence import FinalOrder, Publication
from researchassistant.contracts.v3_transition import ActionDone, FinalSettlement, OpenRound
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_metrics import metrics
from researchassistant.storage.v3_projection import validated
from researchassistant.storage.v3_rows import rows


def compile_release(state: Checkpoint) -> FinalOrder:
    final = state.rounds[-1] if state.rounds else None
    actions = {a.action_id for a in state.history.actions}
    outcomes = {e.action_id: e.outcome for e in state.rounds if isinstance(e, ActionDone)}
    authorized = {
        s.action.action_id for r in state.rounds if isinstance(r, OpenRound) for s in r.searches
    }
    if (
        not isinstance(final, FinalSettlement)
        or final.revision + 1 != state.live.revision
        or final.run != state.identity.ref
        or final.reason in {"unknown", "cancelled", "invalid", "failure"}
        or state.release
        or state.budget.holds
        or state.budget.blocking_unresolved
        or actions != outcomes.keys()
        or not authorized <= actions
        or "cancelled" in outcomes.values()
        or {e.review_id for e in state.reviews if isinstance(e, ReviewIntent)}
        != {e.review_id for e in state.reviews if isinstance(e, ReviewResult)}
        or any(i.state in {"unknown", "cancelled"} for s in state.settlements for i in s.items)
    ):
        raise ValueError("no eligible settled evidence frontier")
    view = validated(state, releasing=True)
    inventory = tuple(r for r in rows(state, view) if r.section == "analyzed")
    if not inventory:
        raise ValueError("no admitted evidence to release")
    totals = metrics(state, view)
    studies = totals.confirmed_studies
    lines = [
        "# Research brief",
        "",
        state.identity.raw_claim,
        "",
        "Deterministically checked against captured text. Not independently reviewed.",
        f"Stop reason: {final.reason}. Stopping does not establish sufficiency.",
        f"Sources: {len(inventory)}. Findings: {totals.admitted_findings}. "
        f"Quotes: {totals.quotes}.",
        f"Confirmed studies: {studies if studies is not None else 'unavailable'}.",
        f"Withheld findings: {len(view.withheld)}.",
    ]
    for lane in state.identity.settings.directions.enabled_directions:
        if not any(r.direction == lane for r in view.rankings):
            lines.append(f"No ranked evidence for {lane.value}.")
    for gap in state.history.gaps:
        if gap.gap_id in final.unresolved_gaps:
            lines.append(f"Unresolved ({gap.direction.value}): {gap.unsupported_component}")
    for outcome in sorted(set(outcomes.values()) - {"settled"}):
        lines.append(f"Actions ending in {outcome}: {list(outcomes.values()).count(outcome)}.")
    lines.extend(view.recommendations.limitations)
    for index, row in enumerate(inventory, 1):
        lines.extend(["", f"## {index}. {row.title or row.url or 'Untitled source'}"])
        lines.extend(x for x in (row.publisher, row.date) if x)
        if row.url and row.title and row.url != row.title:
            lines.append(row.url)
        for rank in row.rankings:
            lines.append(
                f"{rank.direction} #{rank.position} · {rank.score}/5"
                + (" · Recommended" if rank.recommended else "")
            )
        lines.extend(row.warnings)
        for pair in row.originals:
            lines.extend(
                [
                    f"Reporting finding {pair.reporting_finding_id}. "
                    f"Original finding {pair.original_finding_id}.",
                    *pair.discrepancies,
                    *pair.incomplete,
                ]
            )
        for item in row.findings:
            lines.extend(
                [
                    "",
                    f"{item.relationship} · {item.score}/5 · search lane {item.direction} "
                    f"· {item.placement or 'admitted'}",
                    item.proposition,
                    *item.limitations,
                ]
            )
            for q in item.quotes:
                lines.extend(
                    [
                        "",
                        f"{q.role.capitalize()} · {q.location or 'Source text'} "
                        f"· characters {q.start}–{q.end}",
                        q.text,
                    ]
                )
    text = "\n".join(lines) + "\n"
    publication = Publication(
        text=text,
        validation="verified",
        evidence_sha256=digest(
            json.dumps(
                view.model_dump(mode="json", exclude={"evidence_status"}),
                sort_keys=True,
                separators=(",", ":"),
            )
        ),
        settlement_sha256=fingerprint(state),
    )
    return FinalOrder(
        run=state.identity.ref,
        revision=state.live.revision,
        rankings=view.rankings,
        recommendations=view.recommendations,
        publication=publication,
        release_sha256=digest(text),
    )
