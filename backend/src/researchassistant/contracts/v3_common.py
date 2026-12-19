"""Immutable primitives shared by the V3 execution and storage boundaries."""

from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from researchassistant.contracts.model_contracts import StrictModel
from researchassistant.contracts.research_policy import canonical_v2_artifact_json

Text = Annotated[str, Field(pattern=r"\S")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Round = Annotated[int, Field(ge=1, le=6)]
V3_FAMILY = "researchassistant-v3"


class V3Model(StrictModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False, revalidate_instances="always"
    )


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def fingerprint(value: StrictModel) -> str:
    return digest(canonical_v2_artifact_json(value))


class V3RunRef(V3Model):
    pipeline_identity: Literal["researchassistant-v3"]
    run_id: UUID
    claim_sha256: Digest
    execution_sha256: Digest


class IncompatibleRun(ValueError):
    """Saved work belongs to another family or executable configuration."""
