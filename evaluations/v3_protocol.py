"""Preregistered V3 case allocation and five-position arithmetic, version 1."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Literal

Lane = Literal["support", "challenge"]
Origin = Literal["synthetic", "human_judgment"]
FAMILIES = {
    "development": (
        "orchard-irrigation",
        "bus-frequency",
        "home-insulation",
        "composting",
        "library-hours",
        "factory-maintenance",
        "parcel-routing",
        "coastal-erosion",
        "grain-storage",
        "street-lighting",
    ),
    "held_out": (
        "wetland-restoration",
        "museum-admission",
        "port-congestion",
        "solar-panel-cleaning",
        "urban-tree-survival",
        "textile-recycling",
        "broadband-rollout",
        "fishery-closures",
        "workplace-scheduling",
        "wildlife-crossings",
        "appliance-repair",
        "rainwater-harvesting",
    ),
}
KINDS = ("quantitative", "causal", "comparative", "policy")


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(payload: bytes) -> str:
    return sha256(payload).hexdigest()


@dataclass(frozen=True)
class Slot:
    split: str
    family: str
    kind: str
    directions: tuple[Lane, ...]  # first lane gets positions one, three and five


def allocation() -> tuple[Slot, ...]:
    lanes: tuple[tuple[Lane, ...], ...] = (("support",), ("challenge",), ("support", "challenge"))
    return tuple(
        Slot(split, family, KINDS[(i + j) % 4], lane[::-1] if i % 2 else lane)
        for split, families in FAMILIES.items()
        for i, family in enumerate(families)
        for j, lane in enumerate(lanes)
    )


@dataclass(frozen=True)
class Case:
    slot: Slot
    claim: str
    review: bytes  # exact independent review record or synthetic stand-in


def seal(cases: tuple[Case, ...], *, origin: Origin) -> bytes:
    """Commit to a complete ordered panel without disclosing its claims or reviews."""
    if (
        origin not in ("synthetic", "human_judgment")
        or tuple(c.slot for c in cases) != allocation()
    ):
        raise ValueError("unapproved origin, split or allocation")
    seen: set[str] = set()
    records = []
    for case in cases:
        key = " ".join(case.claim.casefold().split())
        if not key or key in seen or not case.review.strip():
            raise ValueError("empty or duplicate claim or missing review")
        seen.add(key)
        records.append(
            {
                **asdict(case.slot),
                "claim_sha256": digest(case.claim.encode()),
                "review_sha256": digest(case.review),
            }
        )
    return canonical({"version": "v3-panel-1", "origin": origin, "records": records})


def verify_panel(cases: tuple[Case, ...], *, trusted_sha256: str, origin: Origin) -> None:
    if digest(seal(cases, origin=origin)) != trusted_sha256:
        raise ValueError("review panel does not match the independent seal")


def synthetic_panel() -> tuple[Case, ...]:
    return tuple(
        Case(slot, f"Synthetic claim {i}", f"Mock review {i}".encode())
        for i, slot in enumerate(allocation())
    )


@dataclass(frozen=True)
class Finding:
    key: str  # adjudicated distinct-finding key, shared by duplicates
    relationship: Literal["support", "challenge", "neutral", "mixed"]
    useful: bool | None


@dataclass(frozen=True)
class Source:
    rank: int
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class Score:
    positions: tuple[str | None, ...]
    lower: int
    upper: int

    @property
    def exact(self) -> int | None:
        return self.lower if self.lower == self.upper else None


def score(sources: tuple[Source, ...], directions: tuple[Lane, ...]) -> Score:
    """Stable source ranks, then nested display order. Never backfill a lost slot."""
    if directions not in (
        ("support",),
        ("challenge",),
        ("support", "challenge"),
        ("challenge", "support"),
    ):
        raise ValueError("invalid lanes")
    ordered = sorted(sources, key=lambda s: s.rank)
    lanes = {
        lane: iter([f for s in ordered for f in s.findings if f.relationship == lane])
        for lane in directions
    }
    seen: set[str] = set()
    positions = []
    lower = unknown = 0
    for i in range(5):
        finding = next(lanes[directions[i % len(directions)]], None)
        positions.append(finding.key if finding else None)
        if finding is None or finding.key in seen:
            continue
        seen.add(finding.key)
        lower += finding.useful is True
        unknown += finding.useful is None
    return Score(tuple(positions), lower, lower + unknown)


def ratio(candidate: int | None, baseline: int | None) -> float | None:
    if not baseline or candidate is None:
        return None
    return candidate / baseline
