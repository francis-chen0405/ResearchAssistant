"""Frozen evidence frontier and round-local, validated progress."""

from pydantic import Field

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_common import Digest, Round, V3Model, V3RunRef


class DirectionScore(V3Model):
    direction: ResearchDirection
    numerator: int = Field(gt=0)
    denominator: int = Field(gt=0)


class Baseline(V3Model):
    run: V3RunRef
    revision: int = Field(ge=0)
    finding_ids: tuple[Digest, ...]
    # A work and normalized proposition identify duplicate observations.
    finding_keys: tuple[tuple[str, str], ...]
    change_ids: tuple[Digest, ...]
    scores: tuple[DirectionScore, ...]


class Progress(V3Model):
    run: V3RunRef
    round_number: Round
    baseline_revision: int = Field(ge=0)
    revision: int = Field(ge=0)
    new_findings: tuple[Digest, ...]
    narrowed_gaps: tuple[Digest, ...]
    qualifications: tuple[Digest, ...]
    improved_directions: tuple[ResearchDirection, ...]

    @property
    def improved(self) -> bool:
        return bool(
            self.new_findings
            or self.narrowed_gaps
            or self.qualifications
            or self.improved_directions
        )
