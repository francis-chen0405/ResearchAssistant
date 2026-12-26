"""Compare two installed retrieval stacks with fixed offline inputs.

Run with a controller Python that has psutil installed. For example,
python scripts/check_retrieval_compatibility.py --control-python /path/to/control/bin/python
--candidate-python /path/to/candidate/bin/python --output /tmp/retrieval-comparison.json

Each target Python must have the corresponding installed ResearchAssistant
distribution. Candidate packages must carry their own matching manifest and
runtime validation. RSS is sampled across the owned process tree and may count
shared pages more than once. Site-packages sizes exclude the interpreter and
desktop shell. This check does not establish a V2-to-V3 size or RAM delta.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

CLAIM = "Annual cost per acre changed"
TEXTS = (
    "Annual cost per acre changed by 25 percent compared with control.",
    "Annual cost per acre was uncertain because the sample was small.",
    "Résultats: the median cost was €42 per acre in Zürich.",
    "Unrelated weather observations were recorded daily.",
    "Represent this sentence for searching relevant passages: " + CLAIM,
    "word " * 600,
)


def _deny_network(event: str, args: tuple[Any, ...]) -> None:
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
        raise RuntimeError("network disabled for retrieval verification")


def _tree_bytes(root: Path) -> int:
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink())


def _worker(phase: Path, result: Path) -> None:
    sys.addaudithook(_deny_network)
    phase.write_text("cold")
    import numpy as np
    import onnxruntime
    import tokenizers

    from researchassistant.common import retrieval
    from researchassistant.contracts.v3_capture import CapturePolicy, MappedSnapshot, mapped_id
    from researchassistant.contracts.v3_passages import PassageQueries
    from researchassistant.evidence.v3_passages import rank_passages
    from researchassistant.providers.v3_web import capture_web

    html = (
        "<h2>Results</h2><p>" + (TEXTS[0] + " ") * 25 + "</p>"
        "<h2>Limitations</h2><p>" + (TEXTS[1] + " ") * 25 + "</p>"
        "<h2>Résumé</h2><p>" + (TEXTS[2] + " ") * 25 + "</p>"
        "<h2>Other</h2><p>" + (TEXTS[3] + " ") * 25 + "</p>"
    )
    doc = capture_web(html.encode(), policy=CapturePolicy.for_claim(CLAIM))
    run, attempt = uuid5(NAMESPACE_URL, "run"), uuid5(NAMESPACE_URL, "attempt")
    url = "https://example.org/synthetic"
    now = datetime(2026, 1, 1, tzinfo=UTC)
    snapshot = MappedSnapshot(
        run_id=run,
        retrieval_attempt_id=attempt,
        snapshot_id=mapped_id(run, attempt, url, doc.map_sha256),
        source_url=url,
        retrieved_at=now,
        created_at=now,
        normalized_text=doc.text,
        snapshot_sha256=doc.mapping.text_sha256,
        word_count=doc.word_count,
        truncated=doc.truncated,
        mapping=doc.mapping,
    )
    inputs = PassageQueries(preview=90, gaps=("sample uncertainty",), terms=("cost per acre",))
    manifest = retrieval._manifest()

    def observe(search: retrieval.LocalSearch) -> dict[str, Any]:
        scores = search.score((*TEXTS[:4], TEXTS[0]), (CLAIM, CLAIM))
        ranked = rank_passages(snapshot, CLAIM, inputs, search)
        assert scores.status.mode == "hybrid"
        assert scores.rows[0] == scores.rows[4], "duplicate passage tie changed"
        spans = {s.sentence_id: s for s in ranked.spans}
        windows = []
        for window in ranked.windows:
            selected = []
            for sid in window.sentence_ids:
                span = spans[sid]
                assert snapshot.normalized_text[span.start : span.end] == span.text
                snapshot.verify_span(span.start, span.end, span.text)
                selected.append([span.start, span.end, span.text])
            windows.append({"scores": window.model_dump(), "selected": selected})
        assert windows, "passage selection unexpectedly empty"
        return {
            "mode": scores.status.mode,
            "rows": [[m.model_dump() for m in row] for row in scores.rows],
            "band": ranked.band,
            "slots": ranked.slots,
            "omissions": ranked.omissions,
            "windows": windows,
        }

    with retrieval.LocalSearch(retrieval.retrieval_settings()) as search:
        cold = observe(search)
        phase.write_text("warm")
        warm = observe(search)
        assert cold == warm, "cold and warm retrieval differ"
        novel = search.score(("A new estimate excludes tax.", *TEXTS[:2]), (CLAIM,))
        warm_novel = [[m.model_dump() for m in row] for row in novel.rows]
        assert novel.status.mode == "hybrid"
        for _ in range(3):
            assert observe(search) == warm
        assert search.score(("A new estimate excludes tax.", *TEXTS[:2]), (CLAIM,)) == novel
    phase.write_text("validation")
    encoder = retrieval._BGE()
    vectors = [encoder.encode(text) for text in TEXTS]
    token_ids = [encoder.tokenizer.encode(text).ids for text in TEXTS]
    norms = [math.sqrt(sum(x * x for x in v)) for v in vectors]
    assert all(len(v) == 384 for v in vectors)
    assert all(abs(n - 1) < 1e-5 for n in norms)
    del encoder
    with retrieval.LocalSearch(retrieval.retrieval_settings(False)) as search:
        keyword = search.score((TEXTS[0], TEXTS[3], TEXTS[0]), (CLAIM,))
    assert keyword.status.mode == "keyword" and keyword.status.reason == "disabled"
    assert keyword.rows[0] == keyword.rows[2] and keyword.rows[0][0].keyword == 1
    root = retrieval.retrieval_directory()
    with tempfile.TemporaryDirectory() as tmp:
        damaged = Path(tmp)
        for name in ("manifest.json", "model_quantized.onnx", "tokenizer.json", "reference.json"):
            shutil.copyfile(root.joinpath(name), damaged / name)
        for fault in ("missing_model", "corrupt_tokenizer", "runtime_drift"):
            if fault == "missing_model":
                (damaged / "model_quantized.onnx").unlink()
            elif fault == "corrupt_tokenizer":
                shutil.copyfile(
                    root.joinpath("model_quantized.onnx"), damaged / "model_quantized.onnx"
                )
                (damaged / "tokenizer.json").write_bytes(b"invalid")
            else:
                shutil.copyfile(root.joinpath("tokenizer.json"), damaged / "tokenizer.json")
            with patch.object(retrieval, "retrieval_directory", return_value=damaged):
                if fault == "runtime_drift":
                    bad = dict(manifest, runtime=dict(manifest["runtime"], numpy="incompatible"))
                    with patch.object(retrieval, "_manifest", return_value=bad):
                        with retrieval.LocalSearch(retrieval.retrieval_settings()) as search:
                            fallback = search.score(TEXTS[:2], (CLAIM,))
                else:
                    with retrieval.LocalSearch(retrieval.retrieval_settings()) as search:
                        fallback = search.score(TEXTS[:2], (CLAIM,))
                assert fallback.status.mode == "keyword"
                assert fallback.status.reason == "bge_unavailable"
    result.write_text(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "platform": sys.platform,
                "versions": {
                    "numpy": np.__version__,
                    "onnxruntime": onnxruntime.__version__,
                    "tokenizers": tokenizers.__version__,
                },
                "site_bytes": _tree_bytes(Path(sysconfig.get_path("purelib"))),
                "assets": {k: manifest[k] for k in ("files", "reference_sha256", "notice_sha256")},
                "vectors": vectors,
                "norms": norms,
                "observations": {**cold, "warm_novel": warm_novel, "token_ids": token_ids},
                "fallback": ["missing_model", "corrupt_tokenizer", "runtime_drift"],
            },
            ensure_ascii=False,
        )
    )


def _children(pid: int) -> list[int]:
    """Enumerate only descendants of the owned process."""
    if sys.platform != "darwin":
        import psutil

        return [p.pid for p in psutil.Process(pid).children(recursive=True)]
    # macOS can deny system-wide PID enumeration while permitting inspection of
    # owned children. proc_listchildpids avoids the system-wide query.
    import ctypes

    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    lib.proc_listchildpids.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
    lib.proc_listchildpids.restype = ctypes.c_int
    found: list[int] = []
    pending = [pid]
    while pending:
        current = pending.pop()
        capacity = 64
        while True:
            buffer = (ctypes.c_int * capacity)()
            count = lib.proc_listchildpids(current, buffer, ctypes.sizeof(buffer))
            if count < 0:
                raise OSError(ctypes.get_errno(), "cannot enumerate owned children")
            if count < capacity:
                break
            capacity *= 2
        children = [int(p) for p in buffer[:count] if p > 0]
        found.extend(children)
        pending.extend(children)
    return found


def _offline_environment(directory: Path) -> dict[str, str]:
    environment = {
        key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC") if key in os.environ
    }
    environment.update(
        PATH=os.defpath,
        HOME=str(directory),
        USERPROFILE=str(directory),
        TEMP=str(directory),
        TMP=str(directory),
        TMPDIR=str(directory),
    )
    return environment


def _measure(python: Path, directory: Path) -> tuple[dict[str, Any], dict[str, int]]:
    import psutil

    directory.mkdir()
    phase, result = directory / "phase", directory / "result.json"
    environment = _offline_environment(directory)
    peaks: dict[str, int] = {}
    with (directory / "worker.log").open("w") as log:
        proc = subprocess.Popen(
            [
                str(python),
                "-I",
                "-B",
                str(Path(__file__).resolve()),
                "--worker",
                str(phase),
                str(result),
            ],
            cwd=directory,
            env=environment,
            stdout=log,
            stderr=log,
        )
        try:
            while proc.poll() is None:
                try:
                    label = phase.read_text() if phase.exists() else "cold"
                    rss = 0
                    for pid in [proc.pid, *_children(proc.pid)]:
                        try:
                            rss += psutil.Process(pid).memory_info().rss
                        except psutil.NoSuchProcess:
                            pass
                    if label:
                        peaks[label] = max(peaks.get(label, 0), rss)
                except (FileNotFoundError, psutil.NoSuchProcess):
                    pass
                time.sleep(0.005)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
        if proc.returncode:
            raise RuntimeError((directory / "worker.log").read_text())
    if not {"cold", "warm"} <= peaks.keys():
        raise RuntimeError(f"incomplete memory samples: {peaks}")
    return json.loads(result.read_text()), peaks


def _compare(left: Any, right: Any, tolerance: float, path: str = "") -> list[str]:
    if isinstance(left, float) and isinstance(right, float):
        return [] if abs(left - right) <= tolerance else [path]
    if type(left) is not type(right):
        return [path]
    if isinstance(left, dict) and isinstance(right, dict) and left.keys() == right.keys():
        return [p for k in left for p in _compare(left[k], right[k], tolerance, f"{path}.{k}")]
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [
            p
            for i, (a, b) in enumerate(zip(left, right, strict=True))
            for p in _compare(a, b, tolerance, f"{path}[{i}]")
        ]
    return [] if left == right else [path]


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        _worker(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control-python", type=Path, required=True)
    parser.add_argument("--candidate-python", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    # Read the existing reference tolerance from the installed control.
    tolerance = float(
        subprocess.check_output(
            [
                str(args.control_python),
                "-I",
                "-B",
                "-c",
                "from researchassistant.common.resources import retrieval_directory; "
                "import json; print(json.loads("
                "retrieval_directory().joinpath('reference.json').read_bytes())"
                "['absolute_tolerance'])",
            ],
            text=True,
            env=_offline_environment(Path(tempfile.gettempdir())),
        )
    )
    with tempfile.TemporaryDirectory(prefix="retrieval-compat-") as tmp:
        control, cp = _measure(args.control_python.absolute(), Path(tmp) / "control")
        candidate, np = _measure(args.candidate_python.absolute(), Path(tmp) / "candidate")
    if control["assets"] != candidate["assets"]:
        raise RuntimeError("model, tokenizer, reference or notice changed")
    vector_errors = _compare(control["vectors"], candidate["vectors"], tolerance, "vectors")
    observations = _compare(
        control["observations"], candidate["observations"], tolerance, "observations"
    )
    max_drift = max(
        abs(a - b)
        for va, vb in zip(control["vectors"], candidate["vectors"], strict=True)
        for a, b in zip(va, vb, strict=True)
    )
    report = {
        "control": {
            k: control[k] for k in ("python", "platform", "versions", "site_bytes", "fallback")
        },
        "candidate": {
            k: candidate[k] for k in ("python", "platform", "versions", "site_bytes", "fallback")
        },
        "tolerance": tolerance,
        "max_vector_absolute_drift": max_drift,
        "vector_mismatches": vector_errors[:20],
        "observation_mismatches": observations[:20],
        "candidate_minus_control_site_bytes": candidate["site_bytes"] - control["site_bytes"],
        "sampled_process_tree_rss_bytes": {"control": cp, "candidate": np},
        "candidate_minus_control_peak_bytes": {k: np[k] - cp[k] for k in ("cold", "warm")},
        "passed": not vector_errors and not observations,
    }
    output = json.dumps(report, indent=2)
    print(output)
    if args.output:
        args.output.write_text(output + "\n")
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
