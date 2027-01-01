"""Worker contention is bounded by inactivity, not time spent in a moving queue."""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from researchassistant.storage.sqlite_policy import DatabaseBusyError
from researchassistant.storage.v3_worker import Worker, _ProgressGate


def _wait_for_queue(gate: _ProgressGate, count: int) -> None:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        with gate._condition:
            if len(gate._waiters) == count:
                return
        Event().wait(0.005)
    raise AssertionError("waiters did not reach the gate")


def test_progress_keeps_fifo_waiters_from_timing_out() -> None:
    gate = _ProgressGate()
    order: list[int] = []
    entered = [Event(), Event(), Event()]
    release = [Event(), Event(), Event()]

    def visit(index: int) -> bool:
        if not gate.acquire(timeout=0.6):
            return False
        try:
            order.append(index)
            entered[index].set()
            assert release[index].wait(2)
            return True
        finally:
            gate.release()

    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(visit, 0)
        assert entered[0].wait(2)
        second = pool.submit(visit, 1)
        _wait_for_queue(gate, 1)
        third = pool.submit(visit, 2)
        _wait_for_queue(gate, 2)
        # The third visit waits longer than its timeout in total, but each
        # preceding owner completes within the inactivity window.
        try:
            Event().wait(0.35)
            release[0].set()
            assert entered[1].wait(2)
            Event().wait(0.35)
            release[1].set()
            assert entered[2].wait(2)
        finally:
            for event in release:
                event.set()
        assert all(result.result(timeout=2) for result in (first, second, third))
    assert order == [0, 1, 2]


def test_stalled_holder_times_out_and_removes_waiter() -> None:
    gate = _ProgressGate()
    with gate:
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert not pool.submit(gate.acquire, 0.05).result(timeout=2)
        assert not gate._waiters
    assert gate.acquire(timeout=0.05)
    gate.release()


def test_short_poll_timeout_does_not_follow_progress() -> None:
    gate = _ProgressGate()
    with gate:
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiter = pool.submit(gate.acquire, 0.15, follow_progress=False)
            _wait_for_queue(gate, 1)
            for _ in range(5):
                Event().wait(0.04)
                gate.progress()
            assert not waiter.result(timeout=1)


def test_busy_error_identifies_waiter_and_holder() -> None:
    worker = Worker.__new__(Worker)
    worker.gate = _ProgressGate()
    worker.valid = True
    assert worker.gate.acquire(label="holder.py:run:12")
    try:
        with pytest.raises(DatabaseBusyError, match="waiting: waiter.py:read:8; holder: holder.py"):
            with worker._exclusive(timeout=0.01, follow_progress=True, label="waiter.py:read:8"):
                pass
    finally:
        worker.gate.release()


def test_restore_progress_extends_wait_without_releasing_gate(tmp_path: Path) -> None:
    from contextlib import closing

    from test_v3_restart import prepare

    from researchassistant.storage import v3_transactions as journal

    path = tmp_path / "restore.db"
    identity, _, _ = prepare(path)
    with closing(journal._connect_existing(path)) as conn:
        snapshot = journal.detach(conn, identity)
    assert len(snapshot.records) >= 4
    gate = _ProgressGate()
    replay_started = Event()
    continue_replay = Event()
    progress_count = 0

    def restore() -> None:
        nonlocal progress_count
        with gate:

            def progress() -> None:
                nonlocal progress_count
                progress_count += 1
                if progress_count == 1:
                    replay_started.set()
                    assert continue_replay.wait(2)
                Event().wait(0.1)
                gate.progress()

            journal.replay_snapshot(snapshot, progress=progress)

    def wait_for_gate() -> bool:
        if not gate.acquire(timeout=0.25):
            return False
        gate.release()
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        replay = pool.submit(restore)
        try:
            assert replay_started.wait(2)
            waiter = pool.submit(wait_for_gate)
            _wait_for_queue(gate, 1)
        finally:
            continue_replay.set()
        assert waiter.result(timeout=3)
        replay.result(timeout=3)
    assert progress_count == len(snapshot.records)
