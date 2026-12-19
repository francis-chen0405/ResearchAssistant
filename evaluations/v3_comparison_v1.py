"""Synthetic-only arithmetic validation for the frozen V3 comparison protocol.

This module cannot load real arms or establish eligibility for an efficacy claim.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass
from decimal import Decimal

from evaluations.v3_baseline import MANIFEST, validate
from evaluations.v3_protocol import FAMILIES, Finding, Lane, Source, score


@dataclass(frozen=True)
class Vote:
    reviewer: str
    qualifies: bool | None


def judgment(votes: tuple[Vote, ...], adjudication: Vote | None = None) -> bool | None:
    """Resolve two independent synthetic votes, retaining unresolved cases as unknown."""
    if len(votes) != 2 or any(not v.reviewer for v in votes):
        raise ValueError("two identified independent reviewers required")
    if votes[0].reviewer == votes[1].reviewer:
        raise ValueError("reviewers must be independent")
    if any(v.qualifies is not None and type(v.qualifies) is not bool for v in votes):
        raise ValueError("invalid judgment")
    if adjudication is not None:
        if (
            not adjudication.reviewer
            or adjudication.reviewer in {v.reviewer for v in votes}
            or (adjudication.qualifies is not None and type(adjudication.qualifies) is not bool)
        ):
            raise ValueError("invalid independent adjudicator")
    if votes[0].qualifies is not None and votes[0].qualifies == votes[1].qualifies:
        return votes[0].qualifies
    return adjudication.qualifies if adjudication is not None else None


@dataclass(frozen=True)
class SourcePosition:
    work: str
    qualifies: bool | None
    study: str | None  # None means lineage is unknown, not a distinct study


def source_metrics(positions: tuple[SourcePosition, ...]) -> dict[str, int]:
    """Score the first five displayed positions in one direction, without refill."""
    if any(
        not p.work or (p.qualifies is not None and type(p.qualifies) is not bool) or p.study == ""
        for p in positions
    ):
        raise ValueError("invalid source position")
    seen: set[str] = set()
    studies: set[str] = set()
    lower = unknown = unknown_study = 0
    for position in positions[:5]:
        if position.work in seen:
            continue
        seen.add(position.work)
        if position.qualifies is True:
            lower += 1
            if position.study is None:
                unknown_study += 1
            else:
                studies.add(position.study)
        elif position.qualifies is None:
            unknown += 1
    return {
        "slots": 5,
        "lower": lower,
        "upper": lower + unknown,
        "verified_studies": len(studies),
        "qualifying_sources_unknown_study": unknown_study,
        "unknown_sources": unknown,
    }


def failed_pair(baseline: int, candidate: int | None, *, failed: bool) -> tuple[int, int]:
    """Preserve known failures as zero; absence without failure is not a score."""
    if type(baseline) is not int or not 0 <= baseline <= 5:
        raise ValueError("invalid baseline score")
    if failed:
        if candidate is not None:
            raise ValueError("failed arm cannot have a score")
        return baseline, 0
    if type(candidate) is not int or not 0 <= candidate <= 5:
        raise ValueError("unknown candidate cannot be scored")
    return baseline, candidate


def aggregate_spend(
    pairs: list[tuple[str | None, str | None]],
) -> dict[str, int | str | bool | None]:
    """Match aggregate realized costs without dropping incomplete pairs."""
    if not pairs:
        raise ValueError("no pairs")
    # Validate even known values on incomplete rows.
    for a, b in pairs:
        for value in (a, b):
            if value is not None:
                spend_match(value, value)
    if any(a is None or b is None for a, b in pairs):
        return {"pairs": len(pairs), "baseline": None, "candidate": None, "matched": None}
    a = sum((Decimal(x) for x, _ in pairs), Decimal(0))
    b = sum((Decimal(y) for _, y in pairs), Decimal(0))
    return {
        "pairs": len(pairs),
        "baseline": str(a),
        "candidate": str(b),
        "matched": spend_match(str(a), str(b)),
    }


def spend_match(baseline: str | None, candidate: str | None) -> bool | None:
    if baseline is None or candidate is None:
        return None
    a, b = Decimal(baseline), Decimal(candidate)
    if not a.is_finite() or not b.is_finite() or min(a, b) < 0:
        raise ValueError("invalid spend")
    return b == 0 if a == 0 else abs(b - a) <= a * Decimal("0.05")


def paired(families: list[list[tuple[int, int]]]) -> dict[str, object]:
    """Synthetic family-cluster arithmetic; not a real-arm confidence verdict."""
    if not families or any(not f for f in families):
        raise ValueError("empty family")
    if any(
        type(a) is not int or type(b) is not int or not (0 <= a <= 5 and 0 <= b <= 5)
        for f in families
        for a, b in f
    ):
        raise ValueError("scores must be between zero and five")
    pairs = [p for f in families for p in f]
    a, b = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
    rng = random.Random(20261212)
    ratios: list[float] = []
    changes: list[float] = []
    undefined = 0
    for _ in range(10000):
        draw = [families[rng.randrange(len(families))] for _ in families]
        x = sum(p[0] for f in draw for p in f)
        y = sum(p[1] for f in draw for p in f)
        changes.append((y - x) / sum(map(len, draw)))
        if x == 0:
            undefined += 1
        else:
            ratios.append(y / x)
    ratios.sort()
    changes.sort()
    complete = len(families) == len(FAMILIES["held_out"])
    interval = None
    if complete and len(ratios) >= 9500:
        interval = _interval(ratios)
    return {
        "n": len(pairs),
        "reading_positions_per_arm": 5 * len(pairs),
        "baseline_total": a,
        "candidate_total": b,
        "mean_difference": (b - a) / len(pairs),
        "ratio": b / a if a else None,
        "ceiling_infeasible": a / len(pairs) > 2.5,
        "ratio_interval": interval,
        "difference_interval": _interval(changes) if complete else None,
        "undefined_resamples": undefined,
    }


def _interval(sorted_values: list[float]) -> list[float]:
    return [sorted_values[math.ceil(q * len(sorted_values)) - 1] for q in (0.025, 0.975)]


def context_counts(sources: tuple[Source, ...], directions: tuple[Lane, ...]) -> dict[str, int]:
    """Count distinct non-slot context separately from the directional primary score."""
    score(sources, directions)  # validate enabled lanes with the frozen scorer
    seen: set[str] = set()
    counts = {"off_direction": 0, "neutral": 0, "mixed": 0}
    for source in sorted(sources, key=lambda item: item.rank):
        for finding in source.findings:
            if finding.key in seen:
                continue
            seen.add(finding.key)
            if finding.relationship in ("neutral", "mixed"):
                counts[finding.relationship] += 1
            elif finding.relationship not in directions:
                counts["off_direction"] += 1
    return counts


def main() -> None:
    validate(MANIFEST.read_bytes())
    item = score(
        (
            Source(
                1,
                (
                    Finding("a", "support", True),
                    Finding("a", "support", True),
                    Finding("b", "support", None),
                ),
            ),
        ),
        ("support",),
    )
    result = {
        "version": "v3-comparison-synthetic-1",
        "origin": "synthetic",
        "fixture_score": {"positions": item.positions, "lower": item.lower, "upper": item.upper},
        "zero_baseline": paired([[(0, 1)]]),
        "ceiling": paired([[(3, 4)]]),
        "deterministic_interval": paired([[(1, 2)]] * 12),
        "spend_mismatch": spend_match("1", "1.06"),
        "failed_pair": paired([[failed_pair(2, None, failed=True)]]),
        "source_metrics": source_metrics(
            (SourcePosition("work-a", True, "study-1"), SourcePosition("work-b", True, "study-1"))
        ),
        "unresolved_judgment": judgment((Vote("reviewer-1", True), Vote("reviewer-2", False))),
        "aggregate_spend": aggregate_spend([("1", "1.1"), ("1", "1")]),
        "quality_verdict": "untested",
        "comparative_arms": {
            name: {"status": "unavailable", "pairs": None, "reason": reason}
            for name, reason in (
                ("v2", "no sealed independently reviewed panel or matched observations"),
                ("ranking_only", "no identical assessed evidence with frozen five-axis judgments"),
                ("bm25", "no accepted matched capture/selection inputs"),
                ("bge_only", "no accepted matched capture/selection inputs"),
                ("hybrid", "no accepted matched capture/selection inputs"),
                ("v3", "production integration is not activated"),
                ("metadata_only_vs_excerpts", "no matched discovery inputs and observations"),
                ("bge_base_vs_minilm", "no eligible matched resource measurements"),
            )
        },
    }
    print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
