"""Offline retrieval checks: real pinned assets and explicitly fake encoder tests."""

import shutil
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock

import pytest

from researchassistant.common import retrieval

ASSETS = Path(__file__).resolve().parents[1] / "backend/src/researchassistant/resources/retrieval"
HAS_ASSETS = all((ASSETS / n).is_file() for n in ("model_quantized.onnx", "tokenizer.json"))
real_assets = pytest.mark.skipif(not HAS_ASSETS, reason="run scripts/prepare_retrieval.py first")


@real_assets
def test_real_offline_smoke_from_unrelated_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = retrieval.offline_smoke()
    assert result["mode"] == "hybrid"
    assert result["dimensions"] == 384


@real_assets
@pytest.mark.parametrize("name", ["model_quantized.onnx", "tokenizer.json"])
def test_real_corrupted_assets_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    for item in ("manifest.json", "reference.json", "model_quantized.onnx", "tokenizer.json"):
        shutil.copyfile(ASSETS / item, tmp_path / item)
    (tmp_path / name).write_bytes(b"corrupt")
    monkeypatch.setattr(retrieval, "retrieval_directory", lambda: tmp_path)
    with pytest.raises(ValueError, match="asset mismatch"):
        retrieval._BGE()


def test_real_fts_tied_ranks_and_unmatched() -> None:
    if not retrieval._probe():
        pytest.skip("SQLite FTS5 unavailable")
    scores = retrieval._lexical(("apple", "apple", "pear"), ("apple",), lambda: None)
    assert scores == [[1.0], [1.0], [0.0]]


def test_missing_fts_and_disabled_semantics_is_typed_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(retrieval, "_probe", lambda: False)
    with retrieval.LocalSearch(retrieval.retrieval_settings(False, True)) as search:
        with pytest.raises(retrieval.RetrievalUnavailable):
            search.score(("apple",), ("apple",))


def test_fake_encoder_shared_session_batches_and_isolated_run_caches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = Lock()
    created = []
    encoded = []
    batches = []

    class FakeEncoder:
        def __init__(self) -> None:
            with lock:
                created.append(1)

        def encode(self, text: str) -> tuple[float, float]:
            with lock:
                encoded.append(text)
            return (1.0, 0.0)

    original = retrieval._CPU.batch

    def tracked_batch(
        self: retrieval._CPU,
        cache: OrderedDict[tuple[str, str], retrieval.Vector],
        identity: str,
        texts: tuple[str, ...],
        check: Callable[[], None],
    ) -> list[retrieval.Vector]:
        with lock:
            batches.append(len(texts))
        return original(self, cache, identity, texts, check)

    monkeypatch.setattr(retrieval, "_BGE", FakeEncoder)
    monkeypatch.setattr(retrieval._CPU, "batch", tracked_batch)
    settings = retrieval.retrieval_settings(True, True)
    with retrieval.LocalSearch(settings) as first, retrieval.LocalSearch(settings) as second:
        docs = tuple(f"document {i}" for i in range(11))
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(scope.score, docs, ("query",)) for scope in (first, second)]
            assert all(f.result().status.mode == "hybrid" for f in futures)
        first.score(docs, ("query",))
        assert len(created) == 1
        assert encoded.count(retrieval.PREFIX + "query") == 2
        assert max(batches) <= retrieval.BATCH
    assert retrieval._shared is None


def test_fake_encoder_cancellation_releases_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    class Cancelled(Exception):
        pass

    class FakeEncoder:
        def encode(self, text: str) -> tuple[float, float]:
            return (1.0, 0.0)

    monkeypatch.setattr(retrieval, "_BGE", FakeEncoder)
    calls = 0

    def check() -> None:
        nonlocal calls
        calls += 1
        if calls == 4:
            raise Cancelled()

    with pytest.raises(Cancelled):
        with retrieval.LocalSearch(retrieval.retrieval_settings(True, True), check) as search:
            search.score(("apple",), ("apple",))
    assert retrieval._shared is None


@real_assets
def test_corrupt_model_falls_back_to_keyword(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for item in ("manifest.json", "reference.json", "model_quantized.onnx", "tokenizer.json"):
        shutil.copyfile(ASSETS / item, tmp_path / item)
    (tmp_path / "model_quantized.onnx").write_bytes(b"corrupt")
    monkeypatch.setattr(retrieval, "retrieval_directory", lambda: tmp_path)
    with retrieval.LocalSearch(retrieval.retrieval_settings()) as search:
        scores = search.score(("apple",), ("apple",))
        assert scores.status.mode == "keyword"
        assert scores.status.reason == "bge_unavailable"


@real_assets
def test_missing_fts_uses_real_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retrieval, "_probe", lambda: False)
    with retrieval.LocalSearch(retrieval.retrieval_settings()) as search:
        scores = search.score(("apple",), ("apple",))
        assert scores.status.mode == "semantic"
        assert scores.status.reason == "fts_unavailable"
        assert scores.rows[0][0].semantic is not None


def test_fake_three_jobs_respect_queue_backpressure(monkeypatch: pytest.MonkeyPatch) -> None:
    entered = Event()
    release = Event()
    waiting = Event()
    original_semaphore = retrieval.BoundedSemaphore

    class ObservedSemaphore:
        def __init__(self, value: int) -> None:
            self.inner = original_semaphore(value)

        def acquire(self, timeout: float) -> bool:
            acquired = self.inner.acquire(timeout=timeout)
            if not acquired:
                waiting.set()
            return acquired

        def release(self) -> None:
            self.inner.release()

    class FakeEncoder:
        def encode(self, text: str) -> tuple[float, float]:
            entered.set()
            assert release.wait(5)
            return (1.0, 0.0)

    monkeypatch.setattr(retrieval, "QUEUE", 1)
    monkeypatch.setattr(retrieval, "BoundedSemaphore", ObservedSemaphore)
    monkeypatch.setattr(retrieval, "_BGE", FakeEncoder)
    try:
        with retrieval.LocalSearch(retrieval.retrieval_settings()) as run:
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = [
                    pool.submit(run.score, (name,), (name,))
                    for name in ("scout", "passages", "citations")
                ]
                assert entered.wait(5)
                assert waiting.wait(5)
                release.set()
                assert all(f.result(timeout=5).status.mode == "hybrid" for f in futures)
    finally:
        release.set()
    assert retrieval._shared is None


def test_real_rank_direction_and_clamped_cosine() -> None:
    with retrieval.LocalSearch(retrieval.retrieval_settings(False)) as search:
        scores = search.score(("apple pear pear", "apple", "apple", "pear"), ("apple", "apple"))
    assert scores.queries == ("apple",)
    assert [row[0].keyword for row in scores.rows] == [1 / 3, 1, 1, 0]
    assert retrieval.cosine_score((1.0,), (-1.000001,)) == 0
    assert retrieval.cosine_score((1.0,), (1.000001,)) == 1
    assert retrieval.cosine_score((1.0, 0.0), (0.0, 1.0)) == 0.5
