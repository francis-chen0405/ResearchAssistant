"""Resource relocation must preserve policy bytes and exact executable identity."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from providers.config import ProviderConfigurationError
from providers.llm import load_prompt_file
from researchassistant.common.resources import PROMPT_NAMES, prompt_directory
from researchassistant.research.discovery_policy import discovery_contract_schema_hash
from researchassistant.runtime import application_runtime
from scripts.verify_distribution import TABLE_SMOKE, expected_payloads

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "backend/src"


def test_distribution_table_smoke_uses_owned_worker_from_unrelated_cwd(tmp_path: Path) -> None:
    subprocess.run([sys.executable, "-I", "-c", TABLE_SMOKE], cwd=tmp_path, check=True)


def test_wheel_rebuild_discards_retired_modules_and_preserves_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from setuptools import Distribution

    from backend._build.build_distribution import BuildPy

    monkeypatch.chdir(tmp_path)
    source = tmp_path / "src/current_package"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("# current package\n")
    (source / "retained.py").write_text("# retained\n")
    configuration = b"# exact build configuration\n"
    (tmp_path / "pyproject.toml").write_bytes(configuration)
    distribution = Distribution(
        {"name": "fixture", "packages": ["current_package"], "package_dir": {"": "src"}}
    )
    distribution.script_name = "setup.py"
    command = BuildPy(distribution)
    command.ensure_finalized()
    build_lib = tmp_path / "build/lib"
    command.build_lib = str(build_lib)
    for retired in (
        "orchestrator.py",
        "researchassistant/research/orchestrator.py",
        "researchassistant/research/historical_execution.py",
    ):
        path = build_lib / retired
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# stale execution\n")
    command.run()
    assert (build_lib / "current_package/retained.py").read_text() == "# retained\n"
    assert not (build_lib / "orchestrator.py").exists()
    assert not (build_lib / "researchassistant/research").exists()
    assert (build_lib / "researchassistant/_distribution/pyproject.toml").read_bytes() == (
        configuration
    )
    (source / "retained.py").unlink()
    command.run()
    assert not (build_lib / "current_package/retained.py").exists()
    assert (source / "__init__.py").read_text() == "# current package\n"


def test_wheel_build_refuses_cleanup_outside_managed_build_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from setuptools import Distribution

    from backend._build.build_distribution import BuildPy

    monkeypatch.chdir(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    marker = source / "keep.py"
    marker.write_text("# source must survive\n")
    command = BuildPy(Distribution())
    command.ensure_finalized()
    command.build_lib = str(source)
    with pytest.raises(ValueError, match="managed build directory"):
        command.run()
    assert marker.read_text() == "# source must survive\n"


def test_all_historical_prompt_bytes_are_present_in_one_canonical_directory() -> None:
    # The V2 evaluation pins the historical inventory byte for byte.
    fixtures = ROOT / "tests/fixtures/packaging"
    recorded = json.loads((fixtures / "prompt-hashes.json").read_text())
    additions = json.loads((fixtures / "v3-prompt-hashes.json").read_text())
    assert recorded.keys().isdisjoint(additions)
    recorded.update(additions)
    resources = prompt_directory()
    actual = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in resources.iterdir()
        if path.name.endswith(".md")
    }
    assert set(PROMPT_NAMES) == recorded.keys()
    assert actual == recorded
    assert not list((ROOT / "prompts").glob("*.md"))
    for name, digest in recorded.items():
        assert load_prompt_file(resources.joinpath(name)).sha256 == digest


def _installed_surface(root: Path) -> None:
    for name, payload in expected_payloads(ROOT).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)


def test_wheel_configuration_resource_preserves_source_identity(tmp_path: Path) -> None:
    _installed_surface(tmp_path)
    assert application_runtime.repository_identity(
        tmp_path
    ) == application_runtime.repository_identity(ROOT)
    assert discovery_contract_schema_hash(tmp_path) == discovery_contract_schema_hash(ROOT)
    configuration = tmp_path / "researchassistant/_distribution/pyproject.toml"
    configuration.write_bytes(configuration.read_bytes() + b"\n# changed build configuration\n")
    assert application_runtime.repository_identity(
        tmp_path
    ) != application_runtime.repository_identity(ROOT)


@pytest.mark.parametrize("name", PROMPT_NAMES)
def test_frozen_identity_rejects_every_missing_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _installed_surface(tmp_path)
    source_identity = application_runtime.repository_identity(ROOT)
    executable = tmp_path / "frozen-backend"
    executable.write_bytes(b"fixture executable")
    monkeypatch.setattr(application_runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr(application_runtime.sys, "executable", str(executable))
    frozen = application_runtime.repository_identity(tmp_path)
    assert frozen != source_identity
    (tmp_path / "researchassistant/prompts" / name).unlink()
    with pytest.raises(ProviderConfigurationError, match="identity surface is incomplete"):
        application_runtime.repository_identity(tmp_path)


def test_prompt_and_font_tampering_change_installed_identity(tmp_path: Path) -> None:
    _installed_surface(tmp_path)
    original = application_runtime.repository_identity(tmp_path)
    prompt = tmp_path / "researchassistant/prompts/search_agent.md"
    prompt.write_bytes(prompt.read_bytes() + b"\nchanged prompt\n")
    changed = application_runtime.repository_identity(tmp_path)
    assert changed != original
    assert discovery_contract_schema_hash(tmp_path) != discovery_contract_schema_hash(ROOT)
    font = tmp_path / "researchassistant/evidence/fonts/unifont-15.0.01.ttf"
    font.write_bytes(font.read_bytes() + b"changed font")
    assert application_runtime.repository_identity(tmp_path) not in {original, changed}
    shutil.copyfile(SOURCE / "researchassistant/prompts/search_agent.md", prompt)
    shutil.copyfile(SOURCE / "researchassistant/evidence/fonts/unifont-15.0.01.ttf", font)
    assert application_runtime.repository_identity(tmp_path) == original


def test_frozen_resources_use_backend_owned_source_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchassistant.common.resources import pdf_font_resource

    source = tmp_path / "backend/src"
    for name, payload in expected_payloads(ROOT).items():
        if name == "researchassistant/_distribution/pyproject.toml":
            path = tmp_path / "backend/pyproject.toml"
        else:
            path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    monkeypatch.setattr(application_runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr(application_runtime.sys, "_MEIPASS", str(tmp_path), raising=False)
    resources = prompt_directory()
    assert resources == source / "researchassistant/prompts"
    assert (
        pdf_font_resource().read_bytes()
        == (ROOT / "backend/src/researchassistant/evidence/fonts/unifont-15.0.01.ttf").read_bytes()
    )
    assert {path.name for path in resources.iterdir()} == set(PROMPT_NAMES)


def test_distribution_retrieval_payload_is_explicit(tmp_path: Path) -> None:
    resources = tmp_path / "backend/src/researchassistant/resources/retrieval"
    resources.mkdir(parents=True)
    for name in (
        "model_quantized.onnx",
        "tokenizer.json",
        "manifest.json",
        "reference.json",
        "NOTICE",
        "secret.txt",
    ):
        (resources / name).write_bytes(b"fixture")
    # Copy only the small mandatory source surfaces required by the auditor.
    for name in ("cli.py", "models.py", "store.py"):
        (tmp_path / "backend/src" / name).write_bytes(b"")
    fonts = tmp_path / "backend/src/researchassistant/evidence/fonts"
    fonts.mkdir(parents=True)
    for name in ("unifont-15.0.01.ttf", "UNIFONT-LICENSE.txt", "README.md"):
        (fonts / name).write_bytes(b"")
    (tmp_path / "backend/pyproject.toml").write_bytes(b"")
    entries = {
        Path(name).name for name in expected_payloads(tmp_path) if "/resources/retrieval/" in name
    }
    assert entries == {
        "model_quantized.onnx",
        "tokenizer.json",
        "manifest.json",
        "reference.json",
        "NOTICE",
    }


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_packaged_retrieval_smoke_rejects_bad_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    from researchassistant.common import retrieval

    source = SOURCE / "researchassistant/resources/retrieval"
    for name in (
        "manifest.json",
        "model_quantized.onnx",
        "tokenizer.json",
        "reference.json",
        "NOTICE",
    ):
        shutil.copyfile(source / name, tmp_path / name)
    if damage == "corrupt":
        (tmp_path / "tokenizer.json").write_bytes(b"corrupt tokenizer")
    else:
        (tmp_path / "model_quantized.onnx").unlink()
    monkeypatch.setattr(retrieval, "retrieval_directory", lambda: tmp_path)
    with pytest.raises(retrieval.RetrievalUnavailable):
        retrieval.offline_smoke()


def test_retrieval_comparison_preserves_structure_and_tolerates_only_float_drift() -> None:
    from scripts.check_retrieval_compatibility import _compare

    original = {"score": 0.5, "offset": 10, "text": ["first", "second"]}
    assert not _compare(original, {**original, "score": 0.50001}, 0.0001)
    assert _compare(original, {**original, "offset": 11}, 0.0001) == [".offset"]
    assert _compare(original, {**original, "text": ["second", "first"]}, 0.0001) == [
        ".text[0]",
        ".text[1]",
    ]
    assert _compare(original, {**original, "score": 1}, 1) == [".score"]


def test_frozen_retrieval_licenses_reject_missing_or_changed_notices(tmp_path: Path) -> None:
    from desktop.build import check_frozen_licenses

    source = tmp_path / "source.txt"
    source.write_bytes(b"license")
    target = Path("licenses/numpy/LICENSE.txt")
    bundle = tmp_path / "bundle"
    with pytest.raises(RuntimeError, match="license mismatch"):
        check_frozen_licenses(bundle, {target: source})
    installed = bundle / target
    installed.parent.mkdir(parents=True)
    installed.write_bytes(source.read_bytes())
    check_frozen_licenses(bundle, {target: source})
    installed.write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="license mismatch"):
        check_frozen_licenses(bundle, {target: source})
