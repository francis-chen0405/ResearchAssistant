from evaluations.v3_review_probe_v1 import run_probe


def test_fault_injection_separates_literal_checks_from_authored_review() -> None:
    result = run_probe()
    assert result == run_probe()
    assert result["control_issues"] == 0
    assert result["insufficient_conclusion_blocked"]
    assert result["missing_review_status"] == "unavailable"
    assert result["independent_human_accuracy"] is None
    assert all(
        f["oracle_review_detected"] and f["oracle_review_status"] == "failed"
        for f in result["faults"]
    )
    assert all(f["literal_detected"] for f in result["faults"] if f["expected_literal_code"])
    assert all(
        f["literal_detected"] is None
        for f in result["faults"]
        if f["expected_literal_code"] is None
    )
