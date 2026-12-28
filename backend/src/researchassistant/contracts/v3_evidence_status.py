"""Evidence coverage and gap judgments shared with synthesis."""

from typing import Literal

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.v3_common import Digest, Text, V3Model
from researchassistant.contracts.v3_director import GapJudgment

EvidenceLevel = Literal["strong", "partial", "conflicting", "insufficient"]


class GapAssessment(V3Model):
    gap_id: Digest
    component: Text
    direction: ResearchDirection
    judgment: GapJudgment | None


class EvidenceStatus(V3Model):
    status: EvidenceLevel
    gaps: tuple[GapAssessment, ...]
    unresolved_gap_ids: tuple[Digest, ...]
    requested_directions: tuple[ResearchDirection, ...]
    unsearched_directions: tuple[ResearchDirection, ...]
