"""Time the offline desktop controller using the V3 integration fixture."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any
from unittest.mock import patch

import pytest
from test_v3_production_composition import test_factory_to_offline_release

from researchassistant.api.live_service import LiveResearchController
from researchassistant.contracts.v3_evidence import Admission, Settlement
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_budget import BudgetFinish


def production_sample() -> dict[str, Any]:
    """Measure from controller start through worker completion and persisted admission."""
    original_start = LiveResearchController.start
    original_run = LiveResearchController._run
    original_reconcile = RunBudget.reconcile
    start: int | None = None
    end: int | None = None
    first_finding: int | None = None

    def start_run(controller: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal start
        if start is None:
            start = perf_counter_ns()
        return original_start(controller, *args, **kwargs)

    def run(controller: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal end
        try:
            return original_run(controller, *args, **kwargs)
        finally:
            if end is None:
                end = perf_counter_ns()

    def reconcile(budget: RunBudget, finish: BudgetFinish) -> None:
        nonlocal first_finding
        original_reconcile(budget, finish)
        if (
            first_finding is None
            and finish.outcome
            and isinstance(finish.outcome.result, Settlement)
            and any(isinstance(item, Admission) for item in finish.outcome.result.items)
        ):
            first_finding = perf_counter_ns()

    with TemporaryDirectory(prefix="v3-production-bench-") as directory:
        with (
            pytest.MonkeyPatch.context() as monkeypatch,
            patch.object(LiveResearchController, "start", start_run),
            patch.object(LiveResearchController, "_run", run),
            patch.object(RunBudget, "reconcile", reconcile),
        ):
            test_factory_to_offline_release(
                Path(directory), monkeypatch, False, True, False, False, True
            )
    assert start is not None and end is not None
    return {
        "end_to_end_ms": (end - start) / 1_000_000,
        "first_admitted_finding_ms": (first_finding - start) / 1_000_000
        if first_finding is not None
        else None,
        "scope": "Controller start through worker completion, with persisted admission timing",
    }
