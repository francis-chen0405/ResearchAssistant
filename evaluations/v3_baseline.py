"""Verify the phase-01 lock and reproduce V2 in a disposable, pinned source tree."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from evaluations.v3_protocol import FAMILIES, canonical, digest, seal, synthetic_panel

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evaluations/cases/v3_baseline_v1"
MANIFEST = CASES / "manifest.json"
COMMIT = "674101985d4b6cc69135102074d05cdd4368d7d2"
LOCK = "eee3f2bea48cf72bc205518fdd062a415b5fad896d5d87709e3fd8c464b881e9"
GROUPS = ("backend", "desktop", "evaluations", "frontend", "scripts", "tests")
INPUTS = (
    "evaluations/v3_fixture.py",
    "evaluations/v3_protocol.py",
    "evaluations/cases/v3_baseline_v1/capture.json",
    "evaluations/cases/v3_baseline_v1/PROTOCOL.md",
    "evaluations/cases/v3_baseline_v1/expected.json",
)
OWNERS = {
    "base": "Short paths relative to backend/src/researchassistant/",
    "stages": "providers/model_choices.py and v2_routing.py bind seven selectable routes. "
    "providers/model_profiles.py retains Standard. No fresh Reviewer or synthesis call.",
    "resume": "research/v2_orchestrator.py checks exact production and discovery bindings. "
    "research/pipeline_compatibility.py only injects LegacyPipelineRunner.",
    "calls": "contracts/research_policy.py and providers/v2_budget.py enforce 160 calls, "
    "1,000,000 tokens (lower limits bind), default $0.20, configurable to $20. "
    "Physical starts retain unknowns. 500,000 is not the active ceiling.",
    "source": "agents/v2_source_selection.py reserves two Extractor plus one Analyst attempt. "
    "agents/v2_deep_analysis.py enforces 3 calls and 60,000 tokens. "
    "providers/v2_budget.py and contracts/research_selection.py retain historical 7.",
    "early": "agents/evidence_checkpoint.py caps early assessment at four affordable sources "
    "before Gap, independently of providers/run_scheduler.py worker limits.",
    "providers": "research/query_execution.py supplies caps before adapter and user overrides. "
    "providers/config.py owns deadlines. Crossref is metadata enrichment, not a search lane. "
    "The synthetic run uses only Exa-shaped search, Wigolo-shaped capture and model doubles.",
    "rounds": "contracts/artifact_keys.py supplies ordered discovery/acquisition keys 1-4. "
    "agents/round_four_authorization.py gates the fourth round.",
    "capture": "providers/normalization.py defaults to 3,000 HTML words, 100 PDF pages, "
    "12,000 PDF words and a 30-second PDF worker deadline. "
    "contracts/research_acquisition.py sets 20 seconds per acquisition request.",
    "admission": "storage/store_schema.py migration 18 widens rounds 1-3 to 1-4, retaining "
    "UNIQUE(run_id, source_id) in v2_ledger_admissions. storage/store.py validates read-only "
    "mode=ro snapshots at schema 7-18 without migration.",
    "selection": "contracts/research_selection.py validates preview selection v3 at 240 "
    "survivors (4 x 60), v1/v2 at 75. The older 100 is not the active ceiling. "
    "agents/v2_source_selection.py caps model input at 24,000 and skips all-fit selection.",
    "api": "api/http_contracts.py ResearchStartInput and platform_support/desktop_settings.py "
    "use 10 sources and depth 30. frontend/scripts/generate_api_contracts.py emits "
    "frontend/lib/generated/api-contracts.ts from OpenAPI.",
    "cli": "backend/src/cli.py delegates to runtime/cli.py. Fresh run requires max tokens, "
    "sets 10 sources and falls back to depth 30 despite help text saying 50.",
    "renderer": "frontend/features/preferences/settings.ts has a 1,000,000 token limit. "
    "frontend/features/preferences/use-preferences.ts and frontend/features/research/presets.ts "
    "use Standard 10/30. Thorough uses 20/50 and $1.",
    "package": "backend/pyproject.toml and runtime/application_runtime.py bind distribution "
    "sources, facades, prompts, font, optional TLS policy and frozen executable. "
    "desktop/build.py stages backend and static renderer. scripts/verify_distribution.py "
    "checks wheel/editable installs.",
}


def hashes(root: Path, names: tuple[str, ...]) -> dict[str, str]:
    return {name: digest((root / name).read_bytes()) for name in names}


def inventory(root: Path) -> dict[str, object]:
    files = {
        p.relative_to(root).as_posix(): digest(p.read_bytes())
        for group in GROUPS
        for p in sorted((root / group).rglob("*"))
        if p.is_file()
    }

    def subset(*prefixes: str) -> dict[str, str]:
        return {k: v for k, v in files.items() if k.startswith(prefixes)}

    return {
        "groups": {g: digest(canonical(subset(g + "/"))) for g in GROUPS},
        "protected": subset(
            "evaluations/cases/",
            "tests/fixtures/",
            "backend/src/researchassistant/prompts/",
            "backend/src/researchassistant/evidence/fonts/",
        ),
        "dependencies": {
            k: v
            for k, v in files.items()
            if k.endswith(
                (
                    "package.json",
                    "package-lock.json",
                    "pnpm-lock.yaml",
                    "pyproject.toml",
                    "requirements.txt",
                    "requirements-build.txt",
                    "requirements-legacy.txt",
                    "constraints.txt",
                )
            )
        },
        "fixture_and_api": subset(
            "tests/test_query_production.py",
            "tests/test_v2_phase12_production.py",
            "frontend/lib/generated/",
        ),
    }


def build(source: dict[str, object], configuration: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": "v3-offline-baseline-1",
        "commit": COMMIT,
        "capture": json.loads((CASES / "capture.json").read_bytes()),
        "source_sha256": source,
        "inputs_sha256": hashes(ROOT, INPUTS),
        "configuration": configuration,
        "owners": OWNERS,
        "origins": {
            "expected.json": "synthetic",
            "replay_receipts": None,
            "reviewed_panel": None,
            "human_judgment": None,
        },
        "panel": {
            "families": FAMILIES,
            "synthetic_seal_sha256": digest(seal(synthetic_panel(), origin="synthetic")),
        },
        "commands": [
            ".venv/bin/python -m evaluations.v3_baseline --replay",
            ".venv/bin/python -m evaluations.v3_baseline --rebuild /tmp/v2-fresh.json",
        ],
    }


def encode(manifest: dict[str, Any]) -> bytes:
    return (json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def validate(raw: bytes, root: Path = ROOT) -> dict[str, Any]:
    manifest = json.loads(raw)
    if digest(canonical(manifest)) != LOCK or raw != encode(manifest):
        raise ValueError("frozen manifest identity mismatch")
    protected = manifest["source_sha256"]["protected"]
    for name, expected in {**protected, **manifest["inputs_sha256"]}.items():
        if digest((root / name).read_bytes()) != expected:
            raise ValueError(f"changed protected input: {name}")
    return manifest


@contextmanager
def export(archive: Path | None = None) -> Iterator[Path]:
    with TemporaryDirectory(prefix="ra-v2-") as temp:
        root = Path(temp)
        if archive is None:
            archive = root / "v2.tar"
            subprocess.run(
                [
                    "git",
                    "--no-replace-objects",
                    "archive",
                    "--format=tar",
                    "-o",
                    str(archive),
                    COMMIT,
                    *GROUPS,
                ],
                check=True,
                cwd=ROOT,
            )
        with tarfile.open(archive, "r:") as bundle:
            for member in bundle:
                if not member.isfile() and not member.isdir():
                    raise ValueError("V2 archive must contain only ordinary files")
                if Path(member.name).parts[0] not in GROUPS or ".." in Path(member.name).parts:
                    raise ValueError("unexpected archive path")
                bundle.extract(member, root, filter="data")
        yield root


def reproduce(manifest: dict[str, Any], archive: Path | None = None) -> tuple[bytes, float, bool]:
    validate(encode(manifest))
    with export(archive) as root:
        source = inventory(root)
        if source != manifest["source_sha256"]:
            raise ValueError("source export does not match frozen V2 bytes")
        child = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "evaluations/v3_fixture.py")],
            cwd=root,
            check=True,
            stdout=subprocess.PIPE,
            timeout=120,
        )
        result = json.loads(child.stdout)
    if canonical(result["observation"]) != canonical(
        json.loads((CASES / "expected.json").read_bytes())
    ):
        raise ValueError("synthetic release or receipt drift")
    rebuilt = build(source, result["configuration"])
    if digest(canonical(rebuilt)) != LOCK:
        raise ValueError("rebuilt manifest differs from frozen identity")
    matched = result["runtime_identity"] == manifest["capture"]["runtime_identity"]
    return encode(rebuilt), result["fixture_seconds"], matched


def publish(path: Path, payload: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(payload)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--replay", action="store_true")
    action.add_argument("--rebuild", type=Path, metavar="NEW_FILE")
    parser.add_argument("--archive", type=Path, help="use a previously exported V2 tar")
    args = parser.parse_args()
    manifest = validate(MANIFEST.read_bytes())
    print("Verified", LOCK)
    if args.replay or args.rebuild:
        raw, seconds, matched = reproduce(manifest, args.archive)
        if args.rebuild:
            publish(args.rebuild, raw)
        print(
            f"Synthetic V2 release verified in {seconds:.6f} s. Runtime identity match: {matched}"
        )
    elif args.archive:
        parser.error("--archive requires --replay or --rebuild")


if __name__ == "__main__":
    main()
