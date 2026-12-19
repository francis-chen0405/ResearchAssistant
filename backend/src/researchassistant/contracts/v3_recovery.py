"""Frozen alternative locations and the capture chosen for downstream work."""

from typing import Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, model_validator

from researchassistant.contracts.v3_capture import CaptureInput
from researchassistant.contracts.v3_common import Digest, Text, V3Model, V3RunRef


class RecoveryLocation(V3Model):
    request: CaptureInput
    # Digest of the saved observation establishing this location.
    observation_sha256: Digest
    permitted: bool

    @model_validator(mode="after")
    def valid(self) -> Self:
        parts = urlsplit(self.request.url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username
            or parts.password
            or not self.permitted
        ):
            raise ValueError("recovery location must be a permitted HTTP location")
        return self


class RecoveryPlan(V3Model):
    run: V3RunRef
    parent_id: UUID
    work_id: Text
    initial_work_key: Text
    initial_url: Text
    alternatives: tuple[RecoveryLocation, ...] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        urls = [item.request.url for item in self.alternatives]
        if len(set(urls)) != len(urls) or self.initial_url in urls:
            raise ValueError("recovery locations must be distinct from the initial location")
        return self


class RecoveryBinding(V3Model):
    run: V3RunRef
    work_id: Text
    recovery_action_id: UUID
    previous_snapshot_id: UUID
    replacement_snapshot_id: UUID

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if self.previous_snapshot_id == self.replacement_snapshot_id:
            raise ValueError("replacement must be a distinct snapshot")
        return self
