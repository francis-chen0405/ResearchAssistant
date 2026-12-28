"""Phase 06 isolated comparison runner. Built-in fixtures are synthetic only."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluations.v3_baseline import COMMIT, MANIFEST, ROOT, validate
from evaluations.v3_comparison_v1 import aggregate_spend
from evaluations.v3_protocol import (
    FAMILIES,
    Case,
    Finding,
    Source,
    canonical,
    digest,
    seal,
    synthetic_panel,
    verify_panel,
)
from evaluations.v3_quality_axes_v1 import QualityRecord, assess_axes, resolve
from evaluations.v3_scoring_v2 import Display, ReviewText, compare_displays

Verifier = Callable[[bytes, bytes], bool]


def frozen_controls() -> dict:
    config = validate(MANIFEST.read_bytes())["configuration"]
    return {
        "desktop_defaults": config["desktop_defaults"],
        "routes": config["active_routes"],
        "provider_caps": config["standard_provider_caps"],
        "deadlines": config["deadlines"],
        "ceilings": config["ceilings"],
        "acquisition": "matched-access-no-unmatched-services",
        "reading_positions": 5,
    }


def identity() -> dict:
    """Hash source content without reading environment variables or credentials."""

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=ROOT)

    names = git(
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
        "backend/src",
        "evaluations",
        "tests",
        "frontend/lib/generated",
        "backend/pyproject.toml",
        "desktop/build.py",
    ).split(b"\0")
    files = {}
    for raw in sorted(set(names)):
        if not raw:
            continue
        name = raw.decode()
        path = ROOT / name
        files[name] = digest(path.read_bytes()) if path.is_file() else None
    versions = {}
    for package in ("pydantic", "httpx", "pytest", "sentence-transformers", "torch"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    return dict(
        head=git("rev-parse", "HEAD").decode().strip(),
        dirty=bool(git("status", "--porcelain")),
        status_sha256=digest(git("status", "--porcelain")),
        source_sha256=digest(canonical(files)),
        files=len(files),
        python=platform.python_version(),
        system=platform.system(),
        machine=platform.machine(),
        sqlite=sqlite3.sqlite_version,
        packages=versions,
    )


def production_identity() -> str:
    names = subprocess.check_output(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "backend/src",
            "backend/pyproject.toml",
            "backend/requirements*.txt",
            "desktop/requirements*.txt",
            "desktop/constraints*.txt",
        ],
        cwd=ROOT,
    ).split(b"\0")
    files = {
        n.decode(): digest((ROOT / n.decode()).read_bytes())
        if (ROOT / n.decode()).is_file()
        else None
        for n in names
        if n
    }
    return digest(canonical(files))


@dataclass(frozen=True)
class Meter:
    model_usd: str | None
    external_usd: str | None
    physical_calls: int | None
    tokens: int | None
    limitations: tuple[str, ...] = ()
    estimated_firecrawl_usd: str | None = None
    reservations_usd: str | None = None
    provider_calls: tuple[tuple[str, int], ...] | None = None
    service_calls: tuple[tuple[str, int], ...] | None = None

    def validate(self) -> None:
        for calls in (self.provider_calls, self.service_calls):
            if calls is None:
                continue
            names = [name for name, _ in calls]
            if len(names) != len(set(names)) or any(
                not name or type(count) is not int or count < 0 for name, count in calls
            ):
                raise ValueError("invalid provider exposure")
        for amount in (
            self.model_usd,
            self.external_usd,
            self.estimated_firecrawl_usd,
            self.reservations_usd,
        ):
            if amount is not None:
                value = Decimal(amount)
                if not value.is_finite() or value < 0:
                    raise ValueError("invalid meter amount")
        for count in (self.physical_calls, self.tokens):
            if count is not None and (type(count) is not int or count < 0):
                raise ValueError("invalid physical exposure")


@dataclass(frozen=True)
class Arm:
    name: str
    origin: str
    assessment_origin: str
    code_identity: str
    build_identity: str
    prompt_identity: str
    retrieval_identity: str
    controls: dict
    round_limit: int
    receipt_sha256: str
    displays: tuple[Display, ...]
    meters: tuple[Meter, ...]
    receipt: dict | None = None
    quality_records: tuple[QualityRecord, ...] = ()
    review_texts: tuple[tuple[ReviewText, ...], ...] = ()
    matched_build: bool = False
    provenance_complete: bool = False
    spending_controls_verified: bool = False
    provider_access: dict | None = None
    timings: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Custody:
    panel_sha256: str
    panel_signature: bytes
    arms_sha256: str
    arms_signature: bytes


def arm_bytes(arms: tuple[Arm, Arm]) -> bytes:
    return canonical([asdict(arm) for arm in arms])


def receipt_record(cases: tuple[Case, ...], arm: Arm) -> dict:
    return {
        "version": "v3-receipt-2",
        "arm": arm.name,
        "origin": arm.origin,
        "code": arm.code_identity,
        "build": arm.build_identity,
        "prompts": arm.prompt_identity,
        "retrieval": arm.retrieval_identity,
        "controls_sha256": digest(canonical(arm.controls)),
        "round_limit": arm.round_limit,
        "claims": [
            {"claim_sha256": digest(c.claim.encode()), "slot": asdict(c.slot)} for c in cases
        ],
        "display_sha256": digest(canonical([asdict(d) for d in arm.displays])),
        "meter_sha256": digest(canonical([asdict(m) for m in arm.meters])),
        "quality_sha256": digest(canonical([asdict(q) for q in arm.quality_records])),
        "review_text_sha256": digest(
            canonical([[asdict(t) for t in row] for row in arm.review_texts])
        ),
        "access_sha256": digest(canonical(arm.provider_access)),
        "timings_sha256": digest(canonical(arm.timings)),
    }


def reviewed_display(
    display: Display, record: QualityRecord, texts: tuple[ReviewText, ...]
) -> tuple[Display, dict | None]:
    if display.sources is None:
        if record.findings or record.works or texts:
            raise ValueError("missing inventory cannot carry reviews")
        return display, None
    expected = {
        f"finding:{i}:{j}"
        for i, source in enumerate(display.sources)
        for j, _ in enumerate(source.findings)
    }
    expected.update(
        f"source:{lane}:{i}" for lane, works in (display.works or ()) for i, _ in enumerate(works)
    )
    if len({t.key for t in texts}) != len(texts) or {t.key for t in texts} != expected:
        raise ValueError("review text inventory does not match displayed evidence")
    if any(
        not all((t.quote, t.locator, t.context, t.statement, t.citation, t.packet_id))
        or len(t.packet_id) != 64
        or any(c not in "0123456789abcdef" for c in t.packet_id)
        for t in texts
    ):
        raise ValueError("review text requires blinded ID, statement, citation and evidence")
    sources, metrics = assess_axes(
        display.sources, display.slot.directions, record, works=display.works
    )
    quality = {
        (w.direction, w.position): resolve((w.qualification,), ("source_qualifies",))[
            "source_qualifies"
        ]
        for w in record.works
        if w.qualification is not None
    }
    works = (
        None
        if display.works is None
        else tuple(
            (
                lane,
                tuple(replace(w, qualifies=quality.get((lane, i))) for i, w in enumerate(items)),
            )
            for lane, items in display.works
        )
    )
    return replace(display, sources=sources, works=works), metrics


def axis_summary(metrics: list[dict | None]) -> dict | None:
    rows = [m for m in metrics if m is not None]
    if not rows:
        return None

    def combine(values: list[dict]) -> dict:
        yes = sum(v["yes"] for v in values)
        no = sum(v["no"] for v in values)
        unknown = sum(v["unknown"] for v in values)
        n = yes + no + unknown
        return dict(
            yes=yes,
            no=no,
            unknown=unknown,
            denominator=n,
            lower=yes / n if n else None,
            upper=(yes + unknown) / n if n else None,
        )

    names = sorted({axis for row in rows for axis in row["finding_axes"]})
    claims = {}
    for axis in sorted({axis for row in rows for axis in row["claim"]}):
        vals = [row["claim"].get(axis) for row in rows]
        claims[axis] = dict(
            yes=sum(v is True for v in vals),
            no=sum(v is False for v in vals),
            unknown=sum(v is None for v in vals),
        )
    return dict(
        finding_axes={a: combine([r["finding_axes"][a] for r in rows]) for a in names},
        source_quality=combine([r["source_quality"] for r in rows]),
        unjudged_source_positions=sum(r["unjudged_source_positions"] for r in rows),
        missing_finding_positions=sum(r["missing_finding_positions"] for r in rows),
        claim=claims,
    )


def _compare(cases: tuple[Case, ...], arms: tuple[Arm, Arm], *, synthetic: bool) -> dict:
    """Score verified inputs. Public output excludes claims and private receipts."""
    if tuple(a.name for a in arms) != ("v2", "v3"):
        raise ValueError("ordered V2/V3 arms required")
    controls = frozen_controls()
    evaluated = []
    axis_metrics = []
    packet_ids = set()
    for arm, rounds in zip(arms, (4, 6), strict=True):
        if synthetic:
            if arm.origin != "synthetic" or arm.assessment_origin != "synthetic":
                raise ValueError("synthetic run cannot accept observed inputs")
        elif (
            arm.origin not in ("replayed", "observed") or arm.assessment_origin != "human_judgment"
        ):
            raise ValueError("real comparison requires independently human-judged observations")
        if not synthetic and arm.name == "v2" and arm.code_identity != COMMIT:
            raise ValueError("V2 must use the pinned revision")
        if not synthetic and arm.name == "v3" and arm.code_identity != production_identity():
            raise ValueError("V3 must use the current production source identity")
        if any(
            type(x) is not bool
            for x in (
                arm.matched_build,
                arm.provenance_complete,
                arm.spending_controls_verified,
            )
        ):
            raise ValueError("invalid custody attestation flags")
        if not all(
            (
                arm.code_identity,
                arm.build_identity,
                arm.prompt_identity,
                arm.retrieval_identity,
                arm.receipt_sha256,
            )
        ):
            raise ValueError("missing arm identity or receipt")
        if (
            canonical(arm.receipt) != canonical(receipt_record(cases, arm))
            or digest(canonical(arm.receipt)) != arm.receipt_sha256
        ):
            raise ValueError("receipt does not bind claims, settings and observations")
        if arm.controls != controls or arm.round_limit != rounds:
            raise ValueError("mismatched frozen settings")
        if len(arm.meters) != len(cases) or len(arm.displays) != len(cases):
            raise ValueError("incomplete arm inventory")
        if not synthetic and len(arm.timings) != len(cases):
            raise ValueError("incomplete timing inventory")
        for timing in arm.timings:
            from evaluations.v3_diagnostics_v1 import number

            for run in timing.get("runs", []):
                if not isinstance(run.get("repeat_id"), str) or not run["repeat_id"]:
                    raise ValueError("timing run requires a repeat identity")
                for field in (
                    "elapsed_seconds",
                    "first_admitted_seconds",
                    "first_useful_seconds",
                ):
                    number(run.get(field))
        if tuple(d.slot for d in arm.displays) != tuple(c.slot for c in cases):
            raise ValueError("missing, duplicate or reordered pair")
        for meter in arm.meters:
            meter.validate()
        if synthetic:
            evaluated.append(arm.displays)
            axis_metrics.append(None)
        else:
            if len(arm.quality_records) != len(cases) or len(arm.review_texts) != len(cases):
                raise ValueError("incomplete independent review inventory")
            for row in arm.review_texts:
                for text in row:
                    if text.packet_id in packet_ids:
                        raise ValueError("duplicate blinded packet identity")
                    packet_ids.add(text.packet_id)
            reviewed = [
                reviewed_display(d, q, t)
                for d, q, t in zip(arm.displays, arm.quality_records, arm.review_texts, strict=True)
            ]
            evaluated.append(tuple(d for d, _ in reviewed))
            axis_metrics.append(tuple(m for _, m in reviewed))
    # Enforce allocation and duplicate claim checks before using either split.
    seal(cases, origin="synthetic" if synthetic else "human_judgment")
    indexes = [i for i, case in enumerate(cases) if case.slot.split == "held_out"]
    slots = tuple(cases[i].slot for i in indexes)
    displays = [tuple(arm[i] for i in indexes) for arm in evaluated]
    scores = compare_displays(slots, displays[0], displays[1], FAMILIES["held_out"])
    # Keep proposition identifiers and private text out of published reports.
    for row in scores["rows"]:
        for name in ("baseline", "candidate"):
            row[name].pop("positions", None)
    meters = [(arms[0].meters[i], arms[1].meters[i]) for i in indexes]
    spend = {}
    for field in ("model_usd", "external_usd"):
        values = [(getattr(a, field), getattr(b, field)) for a, b in meters]
        spend[field] = aggregate_spend(values)
        spend[field]["per_pair"] = values
    gaps = any(
        m.limitations
        or m.physical_calls is None
        or m.tokens is None
        or m.provider_calls is None
        or m.service_calls is None
        or m.estimated_firecrawl_usd is not None
        for pair in meters
        for m in pair
    )
    breaches = any(
        (m.physical_calls is not None and m.physical_calls > 160)
        or (m.tokens is not None and m.tokens > 1_000_000)
        or (m.model_usd is not None and Decimal(m.model_usd) > Decimal("0.20"))
        for pair in meters
        for m in pair
    )
    caps = {c["provider"]: c["max_requests"] for c in controls["provider_caps"]}
    provider_breach = any(
        name not in caps or count > caps[name]
        for pair in meters
        for m in pair
        for name, count in (m.provider_calls or ())
    )
    service_mismatch = any(
        {n for n, c in (a.service_calls or ()) if c} != {n for n, c in (b.service_calls or ()) if c}
        for a, b in meters
    )
    required_access = {"serpsearch", "exa", "openalex", "crossref", "wigolo", "openai"}
    access = [a.provider_access for a in arms]
    access_verified = (
        all(
            isinstance(v, dict)
            and set(v.get("permissions", ())) == required_access
            and set(v.get("availability", {})) == required_access
            and all(x is True for x in v["availability"].values())
            for v in access
        )
        and access[0] == access[1]
    )
    verified = access_verified and all(
        a.matched_build and a.provenance_complete and a.spending_controls_verified for a in arms
    )
    spend_ok = (
        not gaps
        and not provider_breach
        and not service_mismatch
        and all(x["matched"] is True for x in spend.values())
    )
    interval = (scores["paired"] or {}).get("ratio_interval")
    doubling = bool(
        interval and interval[0] >= 2 and spend_ok and not breaches and verified and not synthetic
    )
    timing_rows = []
    for arm in arms:
        for i in indexes:
            for run in arm.timings[i].get("runs", []) if arm.timings else []:
                timing_rows.append(
                    {
                        **run,
                        "arm": arm.name,
                        "origin": "observed"
                        if arm.origin == "observed"
                        else "replay"
                        if arm.origin == "replayed"
                        else "synthetic",
                        "pair_id": digest(
                            canonical([digest(cases[i].claim.encode()), run["repeat_id"]])
                        ),
                        "family_index": FAMILIES["held_out"].index(cases[i].slot.family),
                    }
                )
    from evaluations.v3_diagnostics_v1 import timing_report

    return dict(
        version="v3-comparison-2",
        origin="synthetic" if synthetic else "human_judgment",
        development_claims=len(cases) - len(slots),
        acceptance_claims=len(slots),
        scores=scores,
        spend=spend,
        meter_gaps=bool(gaps),
        budget_breach=breaches,
        matched_spend=spend_ok,
        provider_breach=provider_breach,
        service_access_mismatch=service_mismatch,
        provider_access_verified=access_verified,
        timing=timing_report(timing_rows),
        provenance_and_controls_verified=verified,
        doubling_demonstrated=doubling,
        quality_summary=[
            None if m is None else axis_summary([m[i] for i in indexes]) for m in axis_metrics
        ],
        quality_axes=[None if m is None else [m[i] for i in indexes] for m in axis_metrics],
        quality_verdict=(
            "demonstrated" if doubling else "untested" if synthetic else "inconclusive"
        ),
        identities=[
            dict(
                name=a.name,
                origin=a.origin,
                code=a.code_identity,
                build=a.build_identity,
                prompts=a.prompt_identity,
                retrieval=a.retrieval_identity,
                receipts=a.receipt_sha256,
                controls_sha256=digest(canonical(a.controls)),
                round_limit=a.round_limit,
            )
            for a in arms
        ],
        exposure=[[asdict(a), asdict(b)] for a, b in meters],
    )


def private_comparison(
    cases: tuple[Case, ...],
    custody: Custody,
    *,
    verify: Verifier,
    load_arms: Callable[[], tuple[Arm, Arm]],
) -> dict:
    """Verify custodian signatures before loading private observations.

    The verifier must use the independently trusted custodian key. The arm signature
    covers all observations, controls, provenance and exposure.
    """
    validate(MANIFEST.read_bytes())
    panel = seal(cases, origin="human_judgment")
    if digest(panel) != custody.panel_sha256 or not verify(panel, custody.panel_signature):
        raise ValueError("panel custody verification failed")
    verify_panel(cases, trusted_sha256=custody.panel_sha256, origin="human_judgment")
    arms = load_arms()
    encoded = arm_bytes(arms)
    if digest(encoded) != custody.arms_sha256 or not verify(encoded, custody.arms_signature):
        raise ValueError("arm custody verification failed")
    return _compare(cases, arms, synthetic=False)


def fixture() -> tuple[tuple[Case, ...], tuple[Arm, Arm]]:
    cases = synthetic_panel()
    arms = []
    for name, rounds in (("v2", 4), ("v3", 6)):
        displays, meters = [], []
        for i, case in enumerate(cases):
            failed = name == "v3" and i == 30
            finding = Finding("same", case.slot.directions[0], True)
            display = Display(
                case.slot,
                () if failed else (Source(1, (finding, finding)),),
                () if failed else tuple((d, ()) for d in case.slot.directions),
                "failed" if failed else "complete",
            )
            displays.append(display)
            meters.append(
                Meter("0.01", "0", 1, 100, provider_calls=(("exa", 1),), service_calls=())
            )
        arm = Arm(
            name,
            "synthetic",
            "synthetic",
            "fixture-code",
            "fixture-build",
            "fixture-prompts",
            "fixture-retrieval",
            frozen_controls(),
            rounds,
            "",
            tuple(displays),
            tuple(meters),
        )
        receipt = receipt_record(cases, arm)
        arms.append(replace(arm, receipt=receipt, receipt_sha256=digest(canonical(receipt))))
    return cases, (arms[0], arms[1])


def run_fixture() -> dict:
    """Round-trip a synthetic fixture in a disposable directory."""
    manifest = validate(MANIFEST.read_bytes())
    cases, arms = fixture()
    verify_panel(
        cases,
        trusted_sha256=manifest["panel"]["synthetic_seal_sha256"],
        origin="synthetic",
    )
    with TemporaryDirectory(prefix="ra-v3-comparison-") as directory:
        path = Path(directory) / "synthetic-arms.json"
        path.write_bytes(arm_bytes(arms))
        if digest(path.read_bytes()) != digest(arm_bytes(arms)):
            raise ValueError("fixture seal mismatch")
        result = _compare(cases, arms, synthetic=True)
    result["environment"] = identity()
    result["baseline_lock"] = digest(MANIFEST.read_bytes())
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture", action="store_true", help="run the isolated synthetic comparison"
    )
    args = parser.parse_args()
    if not args.fixture:
        parser.error(
            "choose --fixture; private comparisons require independent custody verification"
        )
    print(json.dumps(run_fixture(), sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
