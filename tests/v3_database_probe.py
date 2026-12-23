"""Opt-in instrumentation for V3 database experiments; never imported by production."""

from collections import Counter
from contextlib import ExitStack
from functools import wraps
from sys import modules
from threading import Lock
from time import perf_counter_ns
from typing import Any
from unittest.mock import patch

from researchassistant.api import live_progress
from researchassistant.api.application_services import live_sources
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_evidence import Settlement
from researchassistant.evidence.v3_admission import FindingPolicy
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.storage import store, store_schema, v3_transactions
from researchassistant.storage.sqlite_policy import PolicyConnection


class DatabaseProbe:
    """Count observed operations, including repeated checks and replayed journal rows."""

    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.timings_ns: Counter[str] = Counter()
        self._lock = Lock()
        self._stack = ExitStack()
        self._held: dict[int, int] = {}

    def _increment(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self.counts[name] += amount

    def _trace(self, statement: str) -> None:
        sql = statement.strip().upper()
        if sql.startswith("PRAGMA QUICK_CHECK"):
            self._increment("quick_checks")
        elif sql.startswith("PRAGMA FOREIGN_KEY_CHECK"):
            self._increment("foreign_key_checks")
        elif sql.startswith("INSERT INTO TEMP.V3_FORECAST_STARTS"):
            self._increment("forecast_history_scans")
        elif sql.startswith("SELECT"):
            self._increment("select_statements")

    def _time(self, name: str, elapsed: int) -> None:
        with self._lock:
            self.timings_ns[name] += elapsed

    def _timed(self, original: Any, name: str) -> Any:
        @wraps(original)
        def timed(*args: Any, **kwargs: Any) -> Any:
            self._increment(name)
            start = perf_counter_ns()
            try:
                return original(*args, **kwargs)
            except BaseException:
                self._increment(name + "_errors")
                raise
            finally:
                self._time(name, perf_counter_ns() - start)

        return timed

    def _publish_timed(self, original: Any) -> Any:
        measured = self._timed(original, "publish")

        @wraps(original)
        def publish(connection: Any, replay: Any, event: Any, created_at: Any) -> Any:
            name = "publish_" + type(event).__name__
            return self._timed(measured, name)(connection, replay, event, created_at)

        return publish

    def _install_lock_timing(self) -> None:
        execute = PolicyConnection.execute
        commit = PolicyConnection.commit
        rollback = PolicyConnection.rollback

        def measured_execute(connection: PolicyConnection, sql: str, parameters: Any = ()) -> Any:
            if sql.strip().upper() != "BEGIN IMMEDIATE":
                return execute(connection, sql, parameters)
            start = perf_counter_ns()
            self._increment("write_lock_attempts")
            try:
                result = execute(connection, sql, parameters)
            except BaseException:
                self._increment("write_lock_errors")
                raise
            finally:
                self._time("write_lock_wait", perf_counter_ns() - start)
            with self._lock:
                self._held[id(connection)] = perf_counter_ns()
            return result

        def finish(connection: PolicyConnection, original: Any) -> None:
            try:
                original(connection)
            finally:
                with self._lock:
                    start = self._held.pop(id(connection), None)
                    if start is not None:
                        self.timings_ns["write_lock_hold"] += perf_counter_ns() - start

        def measured_commit(connection: PolicyConnection) -> None:
            finish(connection, commit)

        def measured_rollback(connection: PolicyConnection) -> None:
            finish(connection, rollback)

        self._stack.enter_context(patch.object(PolicyConnection, "execute", measured_execute))
        self._stack.enter_context(patch.object(PolicyConnection, "commit", measured_commit))
        self._stack.enter_context(patch.object(PolicyConnection, "rollback", measured_rollback))

    def __enter__(self) -> "DatabaseProbe":
        self._install_lock_timing()
        for module, name in (
            (v3_transactions, "read_checkpoint"),
            (v3_transactions, "append"),
            (v3_transactions, "publish"),
            (RunBudget, "_reserve"),
            (RunBudget, "reconcile"),
        ):
            original = getattr(module, name)
            measured = (
                self._publish_timed(original) if name == "publish" else self._timed(original, name)
            )
            self._stack.enter_context(patch.object(module, name, measured))
            # Some production owners import the function directly before the probe starts.
            if module is v3_transactions:
                for module_name, loaded in tuple(modules.items()):
                    if (
                        module_name.startswith("researchassistant.")
                        and loaded is not None
                        and vars(loaded).get(name) is original
                    ):
                        self._stack.enter_context(patch.object(loaded, name, measured))
        for module in (store, store_schema, v3_transactions):
            original = module.connect_database

            @wraps(original)
            def connect(*args: Any, _original: Any = original, **kwargs: Any) -> Any:
                connection = _original(*args, **kwargs)
                self._increment("connections")
                connection.set_trace_callback(self._trace)
                return connection

            self._stack.enter_context(patch.object(module, "connect_database", connect))

        original_replay = v3_transactions.replay_snapshot

        @wraps(original_replay)
        def replay(snapshot: Any, **kwargs: Any) -> Any:
            self._increment("replays")
            self._increment("events_replayed", len(snapshot.records))
            return original_replay(snapshot, **kwargs)

        self._stack.enter_context(patch.object(v3_transactions, "replay_snapshot", replay))
        self._stack.enter_context(patch.object(live_sources, "replay_snapshot", replay))
        self._stack.enter_context(patch.object(live_progress, "replay_snapshot", replay))
        for cls, method in (
            (Assignment, "check_origins"),
            (Settlement, "check_input"),
            (FindingPolicy, "revalidate"),
        ):
            original_method = getattr(cls, method)

            @wraps(original_method)
            def checked(
                *args: Any, _original: Any = original_method, _name: str = method, **kwargs: Any
            ) -> Any:
                self._increment("provenance_" + _name)
                return _original(*args, **kwargs)

            self._stack.enter_context(patch.object(cls, method, checked))
        return self

    def __exit__(self, *args: Any) -> None:
        self._stack.close()
