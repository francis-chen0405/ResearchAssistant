"""Family discriminator and exact claim/executable identity for stored V3 work."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, TypeAdapter

from researchassistant.contracts.research_policy import V2PipelineIdentity
from researchassistant.contracts.v3_common import (
    Text,
    V3Model,
    V3RunRef,
    digest,
    fingerprint,
)
from researchassistant.contracts.v3_settings import V3Settings


class V3Run(V3Model):
    pipeline_identity: Literal["researchassistant-v3"]
    policy_identity: Literal["researchassistant-v3-run-v1"]
    run_id: UUID
    raw_claim: Text
    settings: V3Settings
    executable: Text

    @property
    def ref(self) -> V3RunRef:
        return V3RunRef(
            pipeline_identity=self.pipeline_identity,
            run_id=self.run_id,
            claim_sha256=digest(self.raw_claim),
            execution_sha256=fingerprint(self),
        )


RunIdentity = Annotated[V2PipelineIdentity | V3Run, Field(discriminator="pipeline_identity")]
identity_adapter = TypeAdapter(RunIdentity)
