import pytest

from evaluations.v3_diagnostics_v1 import build_diagnostics, distribution, render_diagnostics


def timing(origin: str = "observed") -> list[dict[str, object]]:
    rows = []
    for i in range(3):
        for arm in ("v2", "v3"):
            rows.append(
                dict(
                    origin=origin,
                    condition="cold",
                    arm=arm,
                    pair_id=str(i),
                    host_id="host",
                    host_os="Darwin",
                    build_id=arm,
                    comparison_id="controls",
                    controls_verified=True,
                    family_index=i,
                    arm_order=["v2", "v3"] if i % 2 == 0 else ["v3", "v2"],
                    status="completed",
                    settled_and_drained=True,
                    elapsed_seconds=10,
                    first_admitted_seconds=2,
                    first_useful_seconds=3,
                    peak_tree_bytes=100,
                    installed_bytes=200,
                    cpu_seconds=2,
                    transient_bytes=5,
                    persistent_growth_bytes=0,
                    worker_wait_seconds=1,
                )
            )
    return rows


def test_timing_gates_and_missing_pairs() -> None:
    rows = timing()
    result = build_diagnostics({"timing_runs": rows})["timing"]["comparisons"]["observed/cold"]
    assert result["status"] == "demonstrated"
    rows[0]["controls_verified"] = False
    result = build_diagnostics({"timing_runs": rows})["timing"]["comparisons"]["observed/cold"]
    assert result["status"] != "demonstrated"
    result = build_diagnostics({"timing_runs": timing("synthetic")})["timing"]["comparisons"][
        "synthetic/cold"
    ]
    assert result["status"] == "inconclusive"
    rows = timing()
    rows[1]["peak_tree_bytes"] = 500_000_100
    result = build_diagnostics({"timing_runs": rows})["timing"]["comparisons"]["observed/cold"]
    assert result["status"] == "regressed"
    assert distribution([None, 0, 10]) == dict(n=2, missing=1, median=5, p95=10)


def test_provider_controls_and_unknown_cost() -> None:
    trial = dict(
        case="fixture",
        origin="synthetic",
        arms={
            "original": dict(
                providers={"exa": ["a"], "other": ["a", "b"]},
                works={"a": dict(relevant=True, capture="full_text", study_id="s")},
                model_usd="0.1",
                external_usd=None,
                useful_findings=1,
            ),
            "exa_web_publications": dict(
                providers={"exa": ["a", "c"]},
                works={"a": dict(relevant=True), "c": dict(relevant=True)},
            ),
        },
        ranking_comparisons=[
            dict(
                name="rank",
                left=dict(candidate_union=["a"], capture_digest="x", order=["a"]),
                right=dict(candidate_union=["a"], capture_digest="y", order=["a"]),
            )
        ],
    )
    result = build_diagnostics({"provider_trials": [trial]})["provider_trials"][0]
    assert result["arms"]["original"]["useful_per_realized_usd"] is None
    assert result["arms"]["original"]["unknown_relevance"] == 1
    assert (
        result["discovery_changes"]["original->exa_web_publications"]["added_known_relevant"] == 1
    )
    assert result["ranking_controls"][0]["same_candidates_and_captures"] is False


def test_empty_and_unauthorized() -> None:
    report = build_diagnostics({})
    assert "untested" in render_diagnostics(report)
    with pytest.raises(ValueError, match="authorization"):
        build_diagnostics({"competitors": [{"tool": "example"}]})
