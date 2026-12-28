"""Independent, blinded axis votes for the frozen five-position protocol.

Reviewer identities and votes must be covered by the custodian's arm signature.
This module checks structure and agreement, and cannot authenticate reviewers.
"""

from dataclasses import dataclass, replace

from evaluations.v3_comparison_v1 import Vote, judgment
from evaluations.v3_protocol import Finding, Source

REQUIRED = (
    "quote",
    "attribution",
    "interpretation",
    "qualifications",
    "numbers",
    "causality",
    "claim_fit",
    "distinct_result",
)
CLAIM_AXES = ("appropriate_abstention", "incorrect_confident_conclusion")


@dataclass(frozen=True)
class AxisVote:
    axis: str
    votes: tuple[Vote, ...]
    adjudication: Vote | None = None


@dataclass(frozen=True)
class FindingAxes:
    # Zero-based indexes into the original displayed source and finding arrays.
    source_index: int
    finding_index: int
    axes: tuple[AxisVote, ...]


@dataclass(frozen=True)
class WorkAxes:
    direction: str
    position: int
    work: str
    quality: AxisVote
    qualification: AxisVote | None = None


@dataclass(frozen=True)
class QualityRecord:
    findings: tuple[FindingAxes, ...] = ()
    works: tuple[WorkAxes, ...] = ()
    claim: tuple[AxisVote, ...] = ()


def resolve(axes: tuple[AxisVote, ...], allowed: tuple[str, ...]) -> dict[str, bool | None]:
    result: dict[str, bool | None] = dict.fromkeys(allowed)
    seen = set()
    for item in axes:
        if item.axis not in result or item.axis in seen:
            raise ValueError("unknown or repeated judgment axis")
        seen.add(item.axis)
        result[item.axis] = judgment(item.votes, item.adjudication)
    return result


def qualifying(axes: dict[str, bool | None]) -> bool | None:
    values = [axes[name] for name in REQUIRED]
    return False if False in values else None if None in values else True


def bounds(values: list[bool | None]) -> dict:
    yes = sum(v is True for v in values)
    unknown = sum(v is None for v in values)
    return dict(
        yes=yes,
        no=len(values) - yes - unknown,
        unknown=unknown,
        denominator=len(values),
        lower=yes / len(values) if values else None,
        upper=(yes + unknown) / len(values) if values else None,
    )


def assess_axes(
    sources: tuple[Source, ...],
    directions: tuple[str, ...],
    record: QualityRecord,
    *,
    works: tuple | None,
) -> tuple[tuple[Source, ...], dict]:
    """Resolve independent judgments and derive usefulness without system grades.

    Missing votes remain unknown. Finding metrics cover occupied directional
    positions; missing positions are separately reported and receive zero credit
    in the frozen primary score.
    """
    by_position = {}
    for item in record.findings:
        key = (item.source_index, item.finding_index)
        if (
            any(type(i) is not int or i < 0 for i in key)
            or key in by_position
            or key[0] >= len(sources)
            or key[1] >= len(sources[key[0]].findings)
        ):
            raise ValueError("invalid finding judgment position")
        by_position[key] = resolve(item.axes, REQUIRED)
    unknown = dict.fromkeys(REQUIRED)
    updated = tuple(
        replace(
            source,
            findings=tuple(
                Finding(f.key, f.relationship, qualifying(by_position.get((i, j), unknown)))
                for j, f in enumerate(source.findings)
            ),
        )
        for i, source in enumerate(sources)
    )
    lanes = {lane: [] for lane in directions}
    if len(lanes) != len(directions) or not lanes or set(lanes) - {"support", "challenge"}:
        raise ValueError("invalid directions")
    for i, source in sorted(enumerate(sources), key=lambda pair: pair[1].rank):
        for j, finding in enumerate(source.findings):
            if finding.relationship in lanes:
                lanes[finding.relationship].append((i, j))
    indexes = dict.fromkeys(directions, 0)
    selected = []
    for n in range(5):
        lane = directions[n % len(directions)]
        i = indexes[lane]
        indexes[lane] += 1
        if i < len(lanes[lane]):
            selected.append(by_position.get(lanes[lane][i], unknown))
    displayed = dict(works) if works is not None else {}
    if works is not None and len(displayed) != len(works):
        raise ValueError("duplicate displayed source direction")
    work_values = []
    seen_works = set()
    for work in record.works:
        key = (work.direction, work.position)
        if (
            work.direction not in lanes
            or type(work.position) is not int
            or not 0 <= work.position < 5
            or key in seen_works
            or not work.work
            or work.quality.axis != "source_quality"
            or work.direction not in displayed
            or work.position >= len(displayed[work.direction])
            or displayed[work.direction][work.position].work != work.work
        ):
            raise ValueError("invalid source quality position")
        seen_works.add(key)
        work_values.append(resolve((work.quality,), ("source_quality",))["source_quality"])
        if work.qualification is not None:
            resolve((work.qualification,), ("source_qualifies",))
    claim = resolve(record.claim, CLAIM_AXES)
    return updated, dict(
        finding_axes={axis: bounds([row[axis] for row in selected]) for axis in REQUIRED},
        occupied_finding_positions=len(selected),
        missing_finding_positions=5 - len(selected),
        source_quality=bounds(work_values),
        source_positions=5 * len(directions),
        unjudged_source_positions=5 * len(directions) - len(work_values),
        claim=claim,
    )
