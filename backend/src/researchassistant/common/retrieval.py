"""Local retrieval. One CPU session and bounded queue, private SQLite per search."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import OrderedDict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import BoundedSemaphore, Lock
from typing import Any

from researchassistant.common.resources import retrieval_directory
from researchassistant.contracts.v3_common import IncompatibleRun, fingerprint
from researchassistant.contracts.v3_retrieval import Match, RetrievalMode, Scores
from researchassistant.contracts.v3_settings import V3LocalRetrieval, V3NamedIdentity

PREFIX = "Represent this sentence for searching relevant passages: "
BATCH = 4
CACHE = 256
QUEUE = 4
Vector = tuple[float, ...]


class RetrievalUnavailable(RuntimeError):
    """No usable retrieval method for this unit of work."""


def _probe() -> bool:
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE docs USING fts5(body)")
            db.execute("INSERT INTO docs VALUES ('probe')")
            return (
                db.execute("SELECT bm25(docs) FROM docs WHERE docs MATCH 'probe'").fetchone()[0] < 0
            )
    except sqlite3.Error:
        return False


def _lexical(
    documents: Sequence[str], queries: tuple[str, ...], check: Callable[[], None]
) -> list[list[float]]:
    # contentless: the index cannot supply evidence text, even accidentally.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(body, content='')")
        for i, doc in enumerate(documents):
            if i % 64 == 0:
                check()
            db.execute("INSERT INTO docs(rowid,body) VALUES (?,?)", (i + 1, doc))
        scores = [[0.0] * len(queries) for _ in documents]
        for j, q in enumerate(queries):
            check()
            tokens = dict.fromkeys(re.findall(r"[^\W_]+", q.casefold()))
            if not tokens:
                continue
            expr = " OR ".join(f'"{t}"' for t in list(tokens)[:256])
            rows = db.execute(
                "SELECT rowid,bm25(docs) AS score FROM docs "
                "WHERE docs MATCH ? ORDER BY score ASC,rowid",
                (expr,),
            )
            previous = None
            for index, (row, score) in enumerate(rows, 1):
                if score != previous:
                    rank = index
                    previous = score
                scores[row - 1][j] = 1.0 / rank
        return scores


def cosine_score(left: Vector, right: Vector) -> float:
    # The encoder has already L2-normalized each row.
    value = (
        math.sumprod(left, right)
        if hasattr(math, "sumprod")
        else sum(a * b for a, b in zip(left, right, strict=True))
    )
    return (max(-1.0, min(1.0, value)) + 1) / 2


class _BGE:
    def __init__(self) -> None:
        import numpy as np
        import onnxruntime as ort
        import tokenizers

        self.np = np
        root = retrieval_directory()
        spec = _manifest()
        for name, version in (
            ("numpy", np.__version__),
            ("onnxruntime", ort.__version__),
            ("tokenizers", tokenizers.__version__),
        ):
            if spec["runtime"][name] != version:
                raise ValueError("retrieval runtime drift")
        for name in ("tokenizer.json", "model_quantized.onnx", "reference.json"):
            with root.joinpath(name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != (
                    spec["reference_sha256"] if name == "reference.json" else spec["files"][name]
                ):
                    raise ValueError(f"retrieval asset mismatch: {name}")
        self.tokenizer = tokenizers.Tokenizer.from_file(str(root.joinpath("tokenizer.json")))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(root.joinpath("model_quantized.onnx")),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        ref = json.loads(root.joinpath("reference.json").read_bytes())
        vector = self.encode(ref["text"])
        if (
            self.tokenizer.encode(ref["text"]).ids != ref["token_ids"]
            or len(ref["vector"]) != 384
            or not np.allclose(vector, ref["vector"], rtol=0, atol=ref["absolute_tolerance"])
            or len(self.tokenizer.encode("word " * 600).ids) != 512
            or self.encode(PREFIX + ref["text"]) == vector
        ):
            raise ValueError("BGE reference or tokenizer mismatch")

    def encode(self, text: str) -> Vector:
        # Dynamic quantization can depend on batch neighbours. Queue four at a
        # time but infer independently so cache hits cannot change another vector.
        np = self.np
        encoded = self.tokenizer.encode(text)
        inputs = {
            key: np.asarray([values], dtype=np.int64)
            for key, values in (
                ("input_ids", encoded.ids),
                ("attention_mask", encoded.attention_mask),
                ("token_type_ids", encoded.type_ids),
            )
        }
        cls = self.session.run(["last_hidden_state"], inputs)[0][0, 0]
        norm = np.linalg.norm(cls)
        if cls.shape != (384,) or not np.isfinite(norm) or norm <= 0:
            raise ValueError("invalid BGE vector")
        return tuple((cls / norm).tolist())


class _CPU:
    """Session lifetime spans overlapping run scopes, never individual workers."""

    def __init__(self) -> None:
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-retrieval")
        self.slots = BoundedSemaphore(QUEUE)
        self.encoder: _BGE | None = None
        self.failed = False
        self.users = 0

    def batch(
        self,
        cache: OrderedDict[tuple[str, str], Vector],
        identity: str,
        texts: tuple[str, ...],
        check: Callable[[], None],
    ) -> list[Vector]:
        result = []
        for text in texts:
            check()
            key = identity, text
            if self.failed:
                raise RetrievalUnavailable("BGE unavailable")
            try:
                if key not in cache:
                    if not self.encoder:
                        self.encoder = _BGE()
                    cache[key] = self.encoder.encode(text)
                    if len(cache) > CACHE:
                        cache.popitem(last=False)
                cache.move_to_end(key)
                result.append(cache[key])
            except Exception as exc:
                self.failed = True
                self.encoder = None
                raise RetrievalUnavailable("BGE unavailable") from exc
        check()
        return result


_guard = Lock()
_shared: _CPU | None = None


class LocalSearch:
    """One per run. The scheduler cancellation callback raises to abort work."""

    def __init__(
        self, settings: V3LocalRetrieval, check: Callable[[], None] = lambda: None
    ) -> None:
        self.settings = settings
        self.check = check
        self.fts = settings.bm25_enabled and _probe()
        self.cache: OrderedDict[tuple[str, str], Vector] = OrderedDict()
        self.identity = fingerprint(settings)
        self.cpu: _CPU | None = None
        self.closed = False

    def __enter__(self) -> LocalSearch:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        global _shared
        with _guard:
            self.closed = True
            if self.cpu:
                self.cpu.users -= 1
                if self.cpu.users == 0:
                    self.cpu.pool.shutdown(wait=True)
                    _shared = None
                self.cpu = None
            self.cache.clear()

    def _check(self) -> None:
        self.check()
        if self.closed:
            raise RuntimeError("closed retrieval scope")

    def _vectors(self, texts: Sequence[str]) -> list[Vector]:
        global _shared
        with _guard:
            self._check()
            if not self.cpu:
                if not _shared:
                    _shared = _CPU()
                self.cpu = _shared
                self.cpu.users += 1
            cpu = self.cpu
        result = []
        for index in range(0, len(texts), BATCH):
            self._check()
            while not cpu.slots.acquire(timeout=0.05):
                self._check()
            try:
                self._check()
                result.extend(
                    cpu.pool.submit(
                        cpu.batch,
                        self.cache,
                        self.identity,
                        tuple(texts[index : index + BATCH]),
                        self._check,
                    ).result()
                )
            finally:
                cpu.slots.release()
        return result

    def score(self, documents: Sequence[str], queries: Sequence[str]) -> Scores:
        self._check()
        inputs = tuple(dict.fromkeys(q for q in queries if q.strip()))
        if (
            not inputs
            or len(inputs) > 64
            or len(documents) > 20000
            or len(inputs) * len(documents) > 150000
            or any(len(t.encode()) > 32768 for t in (*inputs, *documents))
            or sum(len(t.encode()) for t in documents) > 12 * 1024 * 1024
        ):
            raise ValueError("local retrieval input outside bounded policy")
        lexical = semantic = None
        if self.fts:
            try:
                lexical = _lexical(documents, inputs, self._check)
            except sqlite3.Error:
                pass
        if self.settings.embedding_enabled:
            if self.settings != retrieval_settings(True, self.settings.bm25_enabled):
                raise IncompatibleRun("retrieval model or tokenizer identity changed")
            try:
                qs = self._vectors(tuple(PREFIX + q for q in inputs))
                semantic = []
                for start in range(0, len(documents), BATCH):
                    vectors = self._vectors(documents[start : start + BATCH])
                    semantic.extend([[cosine_score(d, q) for q in qs] for d in vectors])
            except RetrievalUnavailable:
                semantic = None
        if lexical is None and semantic is None:
            raise RetrievalUnavailable("neither FTS5 nor BGE is available")
        status = RetrievalMode(
            resources=self.identity,
            mode="keyword" if semantic is None else "semantic" if lexical is None else "hybrid",
            reason=(
                ("bge_unavailable" if self.settings.embedding_enabled else "disabled")
                if semantic is None
                else ("fts_unavailable" if self.settings.bm25_enabled else "fts_disabled")
                if lexical is None
                else None
            ),
        )
        self._check()
        return Scores(
            status=status,
            queries=inputs,
            rows=tuple(
                tuple(
                    Match(
                        keyword=lexical[i][j] if lexical is not None else None,
                        semantic=semantic[i][j] if semantic is not None else None,
                    )
                    for j in range(len(inputs))
                )
                for i in range(len(documents))
            ),
        )


def offline_smoke() -> dict[str, object]:
    with LocalSearch(retrieval_settings()) as search:
        scores = search.score(("apples and pears", "rivers and lakes"), ("apples",))
        if scores.status.mode != "hybrid" or scores.rows[0][0].keyword != 1:
            raise RetrievalUnavailable("packaged retrieval requires working FTS5 and pinned BGE")
        notice = retrieval_directory().joinpath("NOTICE").read_bytes()
        if hashlib.sha256(notice).hexdigest() != _manifest()["notice_sha256"]:
            raise RetrievalUnavailable("missing or changed BGE notices")
        return {"mode": "hybrid", "dimensions": 384, "resources": search.identity}


MANIFEST_DIGEST = "0320304e8a847782e2b40927e32c517050ca15cd27001d75058aa940816f5514"


def _manifest() -> dict[str, Any]:
    raw = retrieval_directory().joinpath("manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_DIGEST:
        raise ValueError("unexpected BGE manifest")
    return json.loads(raw)


def retrieval_settings(embeddings: bool = True, bm25: bool = True) -> V3LocalRetrieval:
    """Freeze expected identities even on a machine missing the optional accelerator."""
    version = "ea104dacec62c0de699686887e3f920caeb4f3e3"
    return V3LocalRetrieval(
        bm25_enabled=bm25,
        embedding_enabled=embeddings,
        tokenizer=V3NamedIdentity(
            name="BERT/WordPiece",
            version=version,
            sha256="d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
        ),
        embedding_model=V3NamedIdentity(
            name="BAAI/bge-small-en-v1.5", version=version, sha256=MANIFEST_DIGEST
        ),
        embedding_weights=V3NamedIdentity(
            name="Xenova/model_quantized.onnx",
            version=version,
            sha256="6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
        ),
    )
