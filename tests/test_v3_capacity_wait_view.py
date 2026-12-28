"""Transient capacity waits remain scoped to the live run."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import uuid4

from researchassistant.providers.run_scheduler import (
    RunScheduler,
    live_scheduler,
    waiting_for_capacity,
)


def test_live_capacity_wait_is_scoped_and_cleared(tmp_path: Path) -> None:
    path, run_id = tmp_path / "run.db", uuid4()
    scheduler = RunScheduler()
    parked = Event()
    scheduler.provider("capture:test", configured=1)

    def wait_for_slot() -> None:
        with scheduler.service_slot("capture:test", parked.set):
            pass

    assert waiting_for_capacity(path, run_id) is None
    with live_scheduler(path, run_id, scheduler), ThreadPoolExecutor(max_workers=1) as pool:
        assert waiting_for_capacity(path, run_id) is False
        with scheduler.service_slot("capture:test", lambda: None):
            future = pool.submit(wait_for_slot)
            assert parked.wait(5)
            assert waiting_for_capacity(path, run_id) is True
            assert waiting_for_capacity(path, uuid4()) is None
        future.result(timeout=5)
        assert waiting_for_capacity(path, run_id) is False
    assert waiting_for_capacity(path, run_id) is None
