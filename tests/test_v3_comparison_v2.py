"""Focused Phase 06 checks. All inputs are authored synthetic fixtures."""

from dataclasses import replace
from pathlib import Path

import pytest

from evaluations.v3_comparison_v2 import (
    Arm,
    Custody,
    _compare,
    arm_bytes,
    fixture,
    private_comparison,
    receipt_record,
    run_fixture,
)
from evaluations.v3_protocol import Case, Finding, Source, canonical, digest, seal
from evaluations.v3_scoring_v2 import Display, evaluate_display


def reseal(cases: tuple[Case, ...], arm: Arm) -> Arm:
    record = receipt_record(cases, arm)
    return replace(arm, receipt=record, receipt_sha256=digest(canonical(record)))


def test_fixture_is_deterministic_and_preserves_failed_pair_and_duplicates() -> None:
    a = run_fixture()
    b = run_fixture()
    assert a == b
    assert a["quality_verdict"] == "untested"
    assert a["scores"]["candidate"]["failures"] == 1
    assert a["scores"]["baseline"]["lower"] == 36
    assert a["scores"]["candidate"]["lower"] == 35
    assert a["scores"]["paired"]["n"] == 36
    assert a["scores"]["paired"]["reading_positions_per_arm"] == 180
    assert not a["doubling_demonstrated"]


def test_settings_and_claim_binding_rejected() -> None:
    cases, (a, b) = fixture()
    altered = replace(b, controls={**b.controls, "reading_positions": 4})
    with pytest.raises(ValueError, match="receipt"):
        _compare(cases, (a, altered), synthetic=True)
    with pytest.raises(ValueError, match="settings"):
        _compare(cases, (a, reseal(cases, altered)), synthetic=True)
    changed = (replace(cases[0], claim="substituted claim"), *cases[1:])
    with pytest.raises(ValueError, match="receipt"):
        _compare(changed, (a, b), synthetic=True)


def test_missing_spend_and_failed_vs_missing() -> None:
    cases, (a, b) = fixture()
    index = 31
    meters = list(b.meters)
    meters[index] = replace(meters[index], external_usd=None)
    displays = list(b.displays)
    displays[index] = Display(cases[index].slot, None, None, "missing")
    b = reseal(cases, replace(b, meters=tuple(meters), displays=tuple(displays)))
    result = _compare(cases, (a, b), synthetic=True)
    assert result["spend"]["external_usd"]["matched"] is None
    assert result["scores"]["candidate"]["missing"] == 1
    assert result["scores"]["candidate"]["failures"] == 1
    assert result["scores"]["paired"] is None
    assert not result["matched_spend"]


def test_display_duplicates_use_first_position_without_refill() -> None:
    cases, _ = fixture()
    slot = cases[0].slot
    first = Finding("same", slot.directions[0], False)
    second = Finding("same", slot.directions[0], True)
    third = Finding("other", slot.directions[0], True)
    result = evaluate_display(Display(slot, (Source(1, (first, second, third)),), (), "complete"))
    assert result["lower"] == result["upper"] == 1
    assert result["positions"][:3] == ("same", "same", "other")


def test_custody_checked_before_private_arm_loading() -> None:
    cases, arms = fixture()
    custody = Custody(
        digest(seal(cases, origin="human_judgment")), b"bad", digest(arm_bytes(arms)), b"bad"
    )

    def forbidden() -> None:
        pytest.fail("private arms must not load before panel verification")

    with pytest.raises(ValueError, match="panel custody"):
        private_comparison(cases, custody, verify=lambda *_: False, load_arms=forbidden)


def test_signed_private_loader_with_ephemeral_custody(tmp_path: Path) -> None:
    import base64
    import json
    import subprocess
    from dataclasses import asdict

    from evaluations.v3_baseline import COMMIT
    from evaluations.v3_comparison_v1 import Vote
    from evaluations.v3_comparison_v2 import production_identity
    from evaluations.v3_private_inputs_v1 import run_private
    from evaluations.v3_quality_axes_v1 import REQUIRED, AxisVote, FindingAxes, QualityRecord
    from evaluations.v3_scoring_v2 import ReviewText

    cases, arms = fixture()
    signed = []
    for arm in arms:
        displays, records, texts = [], [], []
        for i, d in enumerate(arm.displays):
            sources = tuple(Source(s.rank, s.findings[:1]) for s in d.sources)
            displays.append(replace(d, sources=sources))
            if sources:
                axes = tuple(
                    AxisVote(k, (Vote("human-a", True), Vote("human-b", True))) for k in REQUIRED
                )
                records.append(QualityRecord((FindingAxes(0, 0, axes),)))
                texts.append(
                    (
                        ReviewText(
                            "finding:0:0",
                            "quote",
                            "p. 1",
                            "context",
                            "statement",
                            "citation",
                            digest(f"{arm.name}:{i}".encode()),
                        ),
                    )
                )
            else:
                records.append(QualityRecord())
                texts.append(())
        arm = replace(
            arm,
            origin="observed",
            assessment_origin="human_judgment",
            code_identity=COMMIT if arm.name == "v2" else production_identity(),
            displays=tuple(displays),
            quality_records=tuple(records),
            review_texts=tuple(texts),
            timings=tuple({} for _ in cases),
        )
        signed.append(reseal(cases, arm))
    payload = arm_bytes(tuple(signed))
    panel = seal(cases, origin="human_judgment")
    (tmp_path / "panel.json").write_text(
        json.dumps(
            [
                dict(slot=asdict(c.slot), claim=c.claim, review=base64.b64encode(c.review).decode())
                for c in cases
            ]
        )
    )
    (tmp_path / "arms.json").write_bytes(payload)
    private, public = tmp_path / "private.pem", tmp_path / "public.pem"
    subprocess.run(
        [
            "openssl",
            "genpkey",
            "-algorithm",
            "RSA",
            "-pkeyopt",
            "rsa_keygen_bits:2048",
            "-out",
            str(private),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)],
        check=True,
        capture_output=True,
    )
    for name, data in (("panel", panel), ("arms", payload)):
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(private)],
            input=data,
            capture_output=True,
            check=True,
        ).stdout
        (tmp_path / f"{name}.sig").write_bytes(signature)
    kwargs = dict(
        trusted_panel_sha256=digest(panel), trusted_arms_sha256=digest(payload), public_key=public
    )
    result = run_private(tmp_path, **kwargs)
    assert result["quality_verdict"] == "inconclusive"
    assert not result["doubling_demonstrated"]
    assert result["quality_summary"][0]["finding_axes"]["quote"]["yes"] == 36
    changed = json.loads(payload)
    changed[0]["build_identity"] = "tampered"
    (tmp_path / "arms.json").write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="arm custody"):
        run_private(tmp_path, **kwargs)
