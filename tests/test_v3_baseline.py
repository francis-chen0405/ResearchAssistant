"""Phase 01 exercises only the pinned synthetic control and arithmetic examples."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from evaluations import v3_baseline as baseline
from evaluations import v3_protocol as protocol


def test_protected_inputs_and_current_vs_historical_limits() -> None:
    raw = baseline.MANIFEST.read_bytes()
    manifest = baseline.validate(raw)
    config = manifest["configuration"]
    assert config["early_sources"] == 4
    assert config["survivors"] == 240
    assert config["ceilings"]["max_total_tokens"] == 1_000_000
    assert config["semantic_policy"]["deep_analysis_source_physical_call_cap"] == 3
    assert config["desktop_defaults"]["sourceTarget"] == 10
    assert config["desktop_defaults"]["metadataDepth"] == 30
    assert len(config["active_routes"]) == 7
    assert manifest["origins"]["reviewed_panel"] is None
    assert manifest["origins"]["replay_receipts"] is None
    assert baseline.encode(baseline.build(manifest["source_sha256"], config)) == raw
    manifest["origins"]["expected.json"] = "observed"
    with pytest.raises(ValueError, match="identity"):
        baseline.validate(baseline.encode(manifest))


@pytest.mark.parametrize("mutation", ["byte", "relabel", "receipt", "split"])
def test_substituted_inputs_rejected(tmp_path: Path, mutation: str) -> None:
    raw = baseline.MANIFEST.read_bytes()
    manifest = baseline.validate(raw)
    for name in (*manifest["source_sha256"]["protected"], *manifest["inputs_sha256"]):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(baseline.ROOT / name, path)
    frozen = tmp_path / baseline.CASES.relative_to(baseline.ROOT)
    expected = frozen / "expected.json"
    data = json.loads(expected.read_bytes())
    assert data["raw_http_receipts"] is None
    if mutation == "byte":
        with (tmp_path / "evaluations/cases/research_quality/allowance.json").open("ab") as f:
            f.write(b" ")
    elif mutation == "split":
        manifest["panel"]["families"]["held_out"].reverse()
        raw = baseline.encode(manifest)
    else:
        if mutation == "relabel":
            data["origin"] = "observed"
        else:
            data["model_audit"]["completions"].pop()
        expected.write_bytes(baseline.encode(data))
    with pytest.raises(ValueError, match="protected input|identity"):
        baseline.validate(raw, tmp_path)


def test_never_overwrite_a_frozen_observation(tmp_path: Path) -> None:
    output = tmp_path / "observation.json"
    original = (baseline.CASES / "expected.json").read_bytes()
    baseline.publish(output, original)
    with pytest.raises(FileExistsError):
        baseline.publish(output, b"replacement")
    assert output.read_bytes() == original


@pytest.mark.slow
def test_two_disposable_exports_rebuild_byte_identical_manifest() -> None:
    raw = baseline.MANIFEST.read_bytes()
    frozen = baseline.validate(raw)
    available = subprocess.run(
        ["git", "cat-file", "-e", baseline.COMMIT + "^{commit}"],
        cwd=baseline.ROOT,
        capture_output=True,
    )
    if available.returncode:
        pytest.skip("pinned commit missing in shallow checkout; replay with the sealed V2 tar")
    first, _, _ = baseline.reproduce(frozen)
    second, _, _ = baseline.reproduce(frozen)
    assert first == second == raw


def test_archive_drift_rejected_before_execution(tmp_path: Path) -> None:
    import tarfile

    with tarfile.open(tmp_path / "changed.tar", "w") as bundle:
        bundle.add(baseline.ROOT / "tests/test_query_production.py", arcname="backend/changed.py")
    with pytest.raises(ValueError, match="source export"):
        baseline.reproduce(
            baseline.validate(baseline.MANIFEST.read_bytes()), tmp_path / "changed.tar"
        )


def test_sealed_panel_is_disjoint_balanced_and_not_a_human_review() -> None:
    manifest = baseline.validate(baseline.MANIFEST.read_bytes())
    trusted = manifest["panel"]["synthetic_seal_sha256"]
    cases = protocol.synthetic_panel()
    protocol.verify_panel(cases, trusted_sha256=trusted, origin="synthetic")
    families = protocol.FAMILIES
    assert set(families["development"]).isdisjoint(families["held_out"])
    for split, size in (("development", 30), ("held_out", 36)):
        slots = [c.slot for c in cases if c.slot.split == split]
        assert len(slots) == size
        both = [s.directions[0] for s in slots if len(s.directions) == 2]
        assert both.count("support") == both.count("challenge") == size // 6
    with pytest.raises(ValueError, match="seal"):
        protocol.verify_panel(cases, trusted_sha256=trusted, origin="human_judgment")
    for swapped in (
        replace(cases[0], slot=replace(cases[0].slot, split="held_out")),
        replace(cases[0], claim=cases[-1].claim),
        replace(cases[0], claim=cases[0].claim + " "),
        replace(cases[0], review=b"substitute"),
    ):
        with pytest.raises(ValueError):
            protocol.verify_panel((swapped, *cases[1:]), trusted_sha256=trusted, origin="synthetic")


def test_nested_display_ties_empty_duplicate_unknown_and_both_directions() -> None:
    finding = protocol.Finding
    sources = (
        protocol.Source(2, (finding("later", "support", True),)),
        protocol.Source(
            1,
            (
                finding("z", "support", True),
                finding("n", "neutral", True),
                finding("z", "support", True),
                finding("c", "challenge", None),
            ),
        ),
        protocol.Source(1, (finding("a", "support", True), finding("d", "challenge", False))),
    )
    result = protocol.score(sources, ("support", "challenge"))
    assert result.positions == ("z", "c", "z", "d", "a")
    assert (result.lower, result.upper, result.exact) == (2, 3, None)
    assert protocol.score(sources, ("challenge", "support")).positions == ("c", "z", "d", "z", None)
    assert protocol.score(sources, ("support",)).positions == ("z", "z", "a", "later", None)
    empty = protocol.score((), ("support", "challenge"))
    assert empty.exact == 0 and len(empty.positions) == 5
    assert protocol.ratio(2, empty.exact) is None
    assert protocol.ratio(2, result.exact) is None
    assert protocol.ratio(0, 2) == 0
