"""Run-scoped SQLite ownership. Only the executor thread touches the connection."""

from __future__ import annotations

import inspect
import os
import sqlite3
import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from threading import Condition, Lock
from typing import TYPE_CHECKING, TypeVar
from uuid import UUID

from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.contracts.v3_run import V3Run
from researchassistant.storage import store_schema
from researchassistant.storage.database_lock import database_lock_owned
from researchassistant.storage.model_accounting_store import (
    index_v3_forecasts,
    refresh_v3_forecasts,
)
from researchassistant.storage.sqlite_policy import (
    DatabaseBusyError,
    overlapping_database_writes,
)

if TYPE_CHECKING:
    from researchassistant.storage.v3_checkpoint import Replay
    from researchassistant.storage.v3_transactions import ActiveSnapshot

T = TypeVar("T")
_guard = Lock()
_workers: dict[tuple[int, Path, UUID], Worker | None] = {}
_STALL_TIMEOUT = 60.0


def _site() -> str:
    """Identify a caller using code metadata only, never operation arguments."""
    frame = inspect.currentframe()
    assert frame is not None and frame.f_back is not None and frame.f_back.f_back is not None
    caller = frame.f_back.f_back
    del frame  # Avoid retaining the transaction and its caller through a frame cycle.
    while caller.f_code.co_filename == inspect.getfile(contextmanager) and caller.f_back:
        caller = caller.f_back
    return f"{Path(caller.f_code.co_filename).name}:{caller.f_code.co_name}:{caller.f_lineno}"


def lookup(path: Path, run_id: UUID) -> Worker | None:
    with _guard:
        return _workers.get((os.getpid(), path.resolve(), run_id))


def _file(path: Path) -> tuple[int, int]:
    try:
        stat = path.stat()
    except OSError as exc:
        raise IncompatibleRun("lost database or worker lock") from exc
    return stat.st_dev, stat.st_ino


class Transaction:
    """A short-lived capability, revoked before commit or rollback."""

    def __init__(self, worker: Worker) -> None:
        self._worker = worker

    @property
    def run_id(self) -> UUID:
        return self._worker.identity.run_id

    def call(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        def perform() -> T:
            if self._worker.current is not self:
                raise IncompatibleRun("expired V3 transaction")
            return operation(self._worker.connection)

        self._worker.gate.progress()
        try:
            return self._worker.pool.submit(perform).result()
        finally:
            self._worker.gate.progress()


class _ProgressGate:
    """Serve waiters in order, timing out only after a period without progress."""

    def __init__(self) -> None:
        self._condition = Condition()
        self._waiters: deque[object] = deque()
        self._held = False
        self._generation = 0
        self._progress_at = 0.0
        self._holder = "unknown"

    def acquire(
        self, timeout: float | None = None, *, follow_progress: bool = True, label: str = "unknown"
    ) -> bool:
        ticket = object()
        with self._condition:
            self._waiters.append(ticket)
            generation = self._generation
            deadline = None if timeout is None else time.monotonic() + timeout
            try:
                while self._held or self._waiters[0] is not ticket:
                    if follow_progress and self._generation != generation:
                        generation = self._generation
                        deadline = None if timeout is None else self._progress_at + timeout
                    remaining = None if deadline is None else deadline - time.monotonic()
                    if remaining is not None and remaining <= 0:
                        return False
                    self._condition.wait(remaining)
                self._waiters.popleft()
                self._held = True
                self._holder = label
                return True
            finally:
                if ticket in self._waiters:
                    self._waiters.remove(ticket)
                    self._condition.notify_all()

    def progress(self) -> None:
        """Record completed work without waking waiters for every journal row."""
        with self._condition:
            if self._waiters:
                self._generation += 1
                self._progress_at = time.monotonic()

    def release(self) -> None:
        with self._condition:
            if not self._held:
                raise RuntimeError("release unlocked gate")
            self._held = False
            self._holder = "unknown"
            self._generation += 1
            self._progress_at = time.monotonic()
            self._condition.notify_all()

    def holder(self) -> str:
        with self._condition:
            return self._holder

    def __enter__(self) -> _ProgressGate:
        self.acquire()
        return self

    def __exit__(self, *args: object) -> None:
        self.release()


class Worker:
    def __init__(self, path: Path, identity: V3Run) -> None:
        self.path = path
        self.identity = identity
        self.lock_path = path.with_name(path.name + ".mvp5.lock")
        self.files = self._files()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="v3-store")
        self.gate = _ProgressGate()
        self.current: Transaction | None = None
        self.valid = False
        self.cancelled = False
        self.replay: Replay | None = None
        self.snapshot: ActiveSnapshot | None = None

    def invalidate(self) -> None:
        self.replay = None
        self.snapshot = None

    def journal(self) -> Replay:
        """Access only while holding the worker gate and a pinned transaction."""
        from researchassistant.storage.v3_transactions import _restore

        head = (
            self.connection.execute(
                "SELECT max(revision) FROM v3_journal WHERE run_id=?", (str(self.identity.run_id),)
            ).fetchone()[0]
            or 0
        )
        if self.replay is None or self.replay.revision != head:
            self.invalidate()
            self.replay = _restore(self.connection, self.identity, progress=self.gate.progress)
        return self.replay

    def _files(self) -> tuple[tuple[int, int], tuple[int, int]]:
        return _file(self.path), _file(self.lock_path)

    def _check_files(self) -> None:
        if self._files() != self.files:
            raise IncompatibleRun("V3 database or worker lock replaced")

    def _version(self) -> tuple[int, int]:
        return tuple(
            self.connection.execute(f"PRAGMA {name}").fetchone()[0]
            for name in ("schema_version", "data_version")
        )

    def open(self, create_at: datetime | None) -> None:
        from researchassistant.storage.v3_transactions import (
            _connect_existing,
            _identity,
            _insert_run,
        )

        with overlapping_database_writes(str(self.path)):
            conn = self.connection = _connect_existing(self.path)

        def progress() -> int:
            self.gate.progress()
            return 0

        conn.set_progress_handler(progress, 10000)
        try:
            conn.execute("BEGIN")
            if (
                store_schema.validate_recorded_database(conn, allow_pending=False)
                != store_schema.V3_FINDINGS_SCHEMA_VERSION
            ):
                raise IncompatibleRun("V3 schema required")
            self.version = self._version()
            index_v3_forecasts(conn)
            if create_at is not None:
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
                self._check_files()
                if self._version() != self.version:
                    raise IncompatibleRun("database changed before V3 initialization")
                _insert_run(conn, self.identity, create_at)
            if _identity(conn, self.identity.run_id) != self.identity:
                raise IncompatibleRun("changed V3 identity")
            self.cancelled = self._cancelled()
            self._check_files()
            conn.commit()
            self.valid = True
        except BaseException:
            conn.close()
            raise

    def _cancelled(self) -> bool:
        return (
            self.connection.execute(
                "SELECT 1 FROM run_cancellations WHERE run_id=?",
                (str(self.identity.run_id),),
            ).fetchone()
            is not None
        )

    def _begin(self, token: Transaction | None) -> None:
        from researchassistant.storage.v3_transactions import _identity

        conn = self.connection
        try:
            self._check_files()
            conn.execute("BEGIN IMMEDIATE" if token is not None else "BEGIN")
            # Pin the SQLite snapshot before comparing the connection-local counter.
            if _identity(conn, self.identity.run_id) != self.identity:
                raise IncompatibleRun("changed V3 identity")
            version = self._version()
            cancelled = self._cancelled()
            if version != self.version:
                if not cancelled or self.cancelled or version[0] != self.version[0]:
                    raise IncompatibleRun("external V3 database change")
                # Cancellation is the one legitimate independent writer. Drop the
                # write lock and validate its snapshot before allowing settlement.
                conn.rollback()
                conn.execute("BEGIN")
                store_schema.validate_recorded_database(conn, allow_pending=False)
                if self._version() != version or not self._cancelled():
                    raise IncompatibleRun("database changed during cancellation")
                refresh_v3_forecasts(conn)
                conn.commit()
                self.invalidate()
                self.version = version
                self.cancelled = True
                self._begin(token)
                return
            self._check_files()
            self.current = token
            self.changes = conn.total_changes
        except BaseException:
            conn.rollback()
            self.valid = False
            raise

    def _finish(self, commit: bool) -> None:
        self.current = None
        try:
            self._check_files()
            if commit:
                self.connection.commit()
                if self.connection.total_changes != self.changes:
                    self.snapshot = None
        except BaseException:
            self.valid = False
            raise
        finally:
            self.connection.rollback()

    @contextmanager
    def _exclusive(self, *, timeout: float, follow_progress: bool, label: str) -> Iterator[None]:
        if not self.gate.acquire(timeout=timeout, follow_progress=follow_progress, label=label):
            raise DatabaseBusyError(
                f"V3 database worker busy (waiting: {label}; holder: {self.gate.holder()})"
            )
        try:
            if not self.valid:
                raise IncompatibleRun("inactive V3 database worker")
            yield
        finally:
            self.gate.release()

    def read(
        self,
        operation: Callable[[sqlite3.Connection], T],
        *,
        timeout: float = _STALL_TIMEOUT,
        follow_progress: bool = True,
    ) -> T:
        """Pin, detach and release in one visit to the owning thread."""

        def perform() -> T:
            self._begin(None)
            try:
                return operation(self.connection)
            finally:
                self._finish(False)

        with self._exclusive(timeout=timeout, follow_progress=follow_progress, label=_site()):
            return self.pool.submit(perform).result()

    @contextmanager
    def write(self) -> Iterator[Transaction]:
        with self._exclusive(timeout=_STALL_TIMEOUT, follow_progress=True, label=_site()):
            token = Transaction(self)
            try:
                self.pool.submit(self._begin, token).result()
                yield token
            except BaseException:
                # An event may have mutated replay before the first SQL statement.
                self.invalidate()
                self.pool.submit(self._finish, False).result()
                raise
            else:
                self.pool.submit(self._finish, True).result()

    def close(self) -> None:
        self.valid = False
        self.invalidate()
        if hasattr(self, "connection"):
            self.connection.close()


@contextmanager
def active_run(path: Path, identity: V3Run, *, create_at: datetime | None = None) -> Iterator[None]:
    path = path.resolve()
    if not database_lock_owned(path):
        raise IncompatibleRun("V3 validation requires the retained database lock")
    key = os.getpid(), path, identity.run_id
    # Reserve ownership before a fresh manifest can be inserted. Readers that
    # arrive during startup or teardown continue through strict inspection.
    with _guard:
        if any(k[:2] == key[:2] for k in _workers):
            raise IncompatibleRun("duplicate database worker")
        _workers[key] = None
    try:
        worker = Worker(path, identity)
        with worker.pool:
            try:
                worker.pool.submit(worker.open, create_at).result()
                with _guard:
                    _workers[key] = worker
                yield
            finally:
                with _guard:
                    _workers[key] = None
                with worker.gate:
                    worker.pool.submit(worker.close).result()
    finally:
        with _guard:
            del _workers[key]
