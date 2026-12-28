"""Protocol-1 scoring and blinded packet preparation for Phase 06."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import asdict, dataclass

from evaluations.v3_comparison_v1 import (
    SourcePosition,
    Vote,
    context_counts,
    paired,
    source_metrics,
)
from evaluations.v3_protocol import (
    Case,
    Slot,
    Source,
    canonical,
    score,
)


@dataclass(frozen=True)
class ReviewText:
    key: str
    quote: str
    locator: str
    context: str
    statement: str = ""
    citation: str = ""
    packet_id: str = ""


@dataclass(frozen=True)
class Review:
    key: str
    votes: tuple[Vote, ...]
    adjudication: Vote | None = None


def review_packets(
    cases: tuple[Case, ...],
    texts: dict[Slot, tuple[ReviewText, ...]],
    *,
    secret: bytes,
    arm: str,
) -> tuple[list[dict[str, str]], dict[str, tuple[Slot, str]]]:
    """Return a blinded packet and a separate private lookup. Never publish the lookup."""
    if len(secret) < 32 or arm not in ("v2", "v3"):
        raise ValueError("a private random key of at least 32 bytes is required")
    if set(texts) != {case.slot for case in cases}:
        raise ValueError("incomplete review inventory")
    packet: list[dict[str, str]] = []
    private: dict[str, tuple[Slot, str]] = {}
    for case in cases:
        for item in texts[case.slot]:
            if not all(
                (
                    item.key,
                    item.quote,
                    item.locator,
                    item.context,
                    item.statement,
                    item.citation,
                )
            ):
                raise ValueError("review text needs quote, locator and context")
            token = hmac.new(
                secret, canonical([arm, asdict(case.slot), item.key]), hashlib.sha256
            ).hexdigest()
            if token in private:
                raise ValueError("duplicate review identity")
            private[token] = (case.slot, item.key)
            packet.append(
                dict(
                    id=token,
                    claim=case.claim,
                    quote=item.quote,
                    locator=item.locator,
                    context=item.context,
                    statement=item.statement,
                    citation=item.citation,
                )
            )
    # Keyed order is reproducible and independent of display order.
    packet.sort(key=lambda item: hmac.new(secret, item["id"].encode(), hashlib.sha256).digest())
    return packet, private


@dataclass(frozen=True)
class Display:
    slot: Slot
    sources: tuple[Source, ...] | None
    # Each lane is the actual displayed work order, including repeated works.
    works: tuple[tuple[str, tuple[SourcePosition, ...]], ...] | None
    status: str  # complete, failed, timeout, missing


def evaluate_display(display: Display) -> dict:
    if display.status not in ("complete", "failed", "timeout", "missing"):
        raise ValueError("invalid outcome")
    if display.status in ("failed", "timeout"):
        if display.sources not in (None, ()) or display.works not in (None, ()):
            raise ValueError("failed display cannot contain results")
        sources, works = (), ()
    elif display.status == "missing":
        if display.sources is not None or display.works is not None:
            raise ValueError("missing display cannot contain results")
        sources, works = None, None
    else:
        sources, works = display.sources, display.works
    if sources is None:
        result = dict(lower=0, upper=5, positions=None, context=None)
    else:
        for source in sources:
            if type(source.rank) is not int or source.rank < 1:
                raise ValueError("invalid source rank")
            for finding in source.findings:
                if not finding.key or (
                    finding.useful is not None and type(finding.useful) is not bool
                ):
                    raise ValueError("invalid finding")
                if finding.relationship not in (
                    "support",
                    "challenge",
                    "neutral",
                    "mixed",
                ):
                    raise ValueError("invalid relationship")
        s = score(sources, display.slot.directions)
        result = dict(
            lower=s.lower,
            upper=s.upper,
            positions=s.positions,
            context=context_counts(sources, display.slot.directions),
        )
    if works is None:
        result["sources"] = None
        result["study_coverage"] = None
    else:
        lanes = dict(works)
        if len(lanes) != len(works) or set(lanes) != set(display.slot.directions):
            # An empty known display has zero works in each enabled direction.
            if works:
                raise ValueError("invalid source directions")
        result["sources"] = {
            lane: source_metrics(lanes.get(lane, ())) for lane in display.slot.directions
        }
        qualifying = [w for items in lanes.values() for w in items[:5] if w.qualifies is True]
        lineage = {}
        for w in qualifying:
            if w.study is not None:
                if w.work in lineage and lineage[w.work] != w.study:
                    raise ValueError("conflicting study identities across directions")
                lineage[w.work] = w.study
        known = set(lineage.values())
        unknown = {w.work for w in qualifying if w.work not in lineage}
        displayed = [w for items in lanes.values() for w in items[:5]]
        study_works = {(w.study, w.work) for w in qualifying if w.study is not None}
        result["study_coverage"] = dict(
            verified_studies=len(known),
            qualifying_works_unknown_lineage=len(unknown),
            source_positions=5 * len(display.slot.directions),
            occupied_positions=len(displayed),
            duplicate_work_positions=len(displayed) - len({w.work for w in displayed}),
            duplicate_study_works=len(study_works) - len(known),
        )
    result["status"] = display.status
    return result


def compare_displays(
    slots: tuple[Slot, ...],
    left: tuple[Display, ...],
    right: tuple[Display, ...],
    family_order: tuple[str, ...],
) -> dict:
    if (
        len(set(slots)) != len(slots)
        or tuple(d.slot for d in left) != slots
        or tuple(d.slot for d in right) != slots
    ):
        raise ValueError("missing, duplicate or reordered pair")
    if len(set(family_order)) != len(family_order) or set(family_order) != {
        s.family for s in slots
    }:
        raise ValueError("invalid family allocation")
    rows = []
    for a, b in zip(left, right, strict=True):
        x, y = evaluate_display(a), evaluate_display(b)
        rows.append(
            dict(
                slot=asdict(a.slot),
                baseline=x,
                candidate=y,
                difference_bounds=[y["lower"] - x["upper"], y["upper"] - x["lower"]],
            )
        )

    def totals(arm: str) -> dict:
        return dict(
            lower=sum(r[arm]["lower"] for r in rows),
            upper=sum(r[arm]["upper"] for r in rows),
            failures=sum(r[arm]["status"] in ("failed", "timeout") for r in rows),
            missing=sum(r[arm]["status"] == "missing" for r in rows),
            positions=5 * len(rows),
        )

    a, b = totals("baseline"), totals("candidate")

    def coverage(arm: str) -> dict:
        displays = [r[arm] for r in rows]
        known = [d["study_coverage"] for d in displays if d.get("study_coverage") is not None]
        return dict(
            verified_study_claims=sum(d["verified_studies"] for d in known),
            qualifying_work_claims_unknown_lineage=sum(
                d["qualifying_works_unknown_lineage"] for d in known
            ),
            **{
                k: sum(d[k] for d in known)
                for k in (
                    "source_positions",
                    "occupied_positions",
                    "duplicate_work_positions",
                    "duplicate_study_works",
                )
            },
            missing_inventories=len(displays) - len(known),
        )

    exact = a["lower"] == a["upper"] and b["lower"] == b["upper"]
    boot = None
    if exact:
        groups = [
            [
                (r["baseline"]["lower"], r["candidate"]["lower"])
                for r in rows
                if r["slot"]["family"] == family
            ]
            for family in family_order
        ]
        boot = paired(groups)
    return dict(
        rows=rows,
        baseline=a,
        candidate=b,
        paired=boot,
        study_coverage={
            "baseline": coverage("baseline"),
            "candidate": coverage("candidate"),
        },
        baseline_mean_bounds=[a["lower"] / len(rows), a["upper"] / len(rows)],
        candidate_mean_bounds=[b["lower"] / len(rows), b["upper"] / len(rows)],
        ratio_bounds=[
            b["lower"] / a["upper"] if a["upper"] else None,
            b["upper"] / a["lower"] if a["lower"] else None,
        ],
        ceiling_infeasible=a["lower"] / len(rows) > 2.5,
        ceiling_possibly_infeasible=a["upper"] / len(rows) > 2.5,
        difference_bounds=[
            (b["lower"] - a["upper"]) / len(rows),
            (b["upper"] - a["lower"]) / len(rows),
        ],
    )
