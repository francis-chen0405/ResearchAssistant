"""Typed compatibility boundaries for the historical provider pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol
from uuid import UUID

from researchassistant.contracts.models import ResearchControls
from researchassistant.contracts.provider_results import ProviderPipelineResult
from researchassistant.contracts.research_policy import V2PipelineIdentity
from researchassistant.contracts.v3_common import IncompatibleRun, fingerprint
from researchassistant.contracts.v3_run import RunIdentity, V3Run
from researchassistant.providers.mimo_factory import MimoProviderFactoryConfig
from researchassistant.storage.v3_transactions import saved_identity


class LegacyPipelineRunner(Protocol):
    """Callable boundary for explicitly selected historical pipeline runs."""

    def __call__(
        self,
        raw_claim: str,
        *,
        db_path: str | Path,
        factory_config: MimoProviderFactoryConfig,
        run_id: UUID,
        research_controls: ResearchControls,
    ) -> ProviderPipelineResult: ...


def require_compatible_identity(requested: RunIdentity, saved: RunIdentity | None) -> None:
    """A current schema or a policy suffix never conveys execution permission."""
    if saved is not None and (
        type(requested) is not type(saved) or fingerprint(requested) != fingerprint(saved)
    ):
        raise IncompatibleRun("run family, claim or executable settings changed; start a new run")


def require_v2_resume_compatible(path: Path, run_id: UUID) -> None:
    """Check the saved execution family under the caller's database lock.

    Settings and V3 inspection support do not imply a compatible executor. Do
    this before constructing providers or starting workers; the V2 runner also
    retains its independent exact executable and claim checks.
    """
    saved = saved_identity(path, run_id, requesting_v3=False)
    if isinstance(saved, V3Run):
        raise IncompatibleRun(
            "Saved V3 run cannot resume in the current V2 executor. "
            "Its saved evidence remains available for inspection."
        )
    require_compatible_identity(V2PipelineIdentity(), saved)
