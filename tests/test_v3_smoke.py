"""The optional smoke run exercises only synthetic offline production adapters."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from evaluations.v3_smoke_corpus import CLAIM, RECORDS, SOURCE_TEXT, corpus_digest


def test_smoke_corpus_is_stable_and_unique() -> None:
    assert CLAIM and SOURCE_TEXT
    assert len(RECORDS) == len({url for url, _ in RECORDS}) == 5
    assert corpus_digest() == corpus_digest()


@pytest.mark.slow
def test_offline_smoke_composition() -> None:
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(root / "backend/src"), str(root))))
    proc = subprocess.run(
        [sys.executable, "-m", "evaluations.v3_smoke"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    result = json.loads(proc.stdout)
    assert result["origin"] == "synthetic"
    assert result["verdict"] == "diagnostic_only_unpaired_non_acceptance"
    assert result["corpus_sha256"] == corpus_digest()
    assert result["v2"]["released"] and result["v3"]["released"]
    assert result["v2"]["calls"]["model"] > 0
    assert result["v3"]["calls"]["AnalysisResponse"] > 0
    assert result["v3"]["calls"]["Draft"] == 1
    assert result["v3"]["calls"]["ReviewResponse"] == 1
    assert result["v3"]["model_stage_meter"]["synthesizer"]["physical_calls"] == 1
    assert result["v3"]["model_stage_meter"]["reviewer"]["usd"] is not None
    assert "Independent review: passed." in result["v3"]["publication"]["text"]
    assert result["v3"]["admitted"] > 0
