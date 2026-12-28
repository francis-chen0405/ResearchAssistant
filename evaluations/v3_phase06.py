"""Build the three Phase 06 reports from offline data only."""

import argparse
import json
from pathlib import Path

from evaluations.v3_comparison_v2 import ROOT, run_fixture
from evaluations.v3_diagnostics_v1 import JsonObject, build_diagnostics, render_diagnostics
from evaluations.v3_review_probe_v1 import run_probe


def build(data: JsonObject | None = None, matched: JsonObject | None = None) -> JsonObject:
    data = dict(data or {})
    if "phase04" not in data:
        paths = {
            name: ROOT / f"docs/benchmarks/v3-phase04-offline-{name}.json"
            for name in ("before", "after")
        }
        if all(path.is_file() for path in paths.values()):
            data["phase04"] = {name: json.loads(path.read_bytes()) for name, path in paths.items()}
    diagnostics = build_diagnostics(data)
    smoke_path = ROOT / "docs/benchmarks/v3-phase06-offline-smoke.json"
    smoke = json.loads(smoke_path.read_bytes()) if smoke_path.is_file() else None
    smoke_summary = (
        None
        if smoke is None
        else {
            "origin": smoke["origin"],
            "verdict": smoke["verdict"],
            "corpus_sha256": smoke["corpus_sha256"],
            "v2_commit": smoke["v2_commit"],
            "v3_production_identity": smoke.get("v3_production_identity"),
            "arms": {
                name: {
                    key: smoke[name].get(key)
                    for key in (
                        "state",
                        "released",
                        "wall_seconds",
                        "first_admission_seconds",
                        "calls",
                        "budget",
                        "model_stage_meter",
                    )
                }
                for name in ("v2", "v3")
            },
            "artifact": "docs/benchmarks/v3-phase06-offline-smoke.json",
        }
    )
    historical = {
        name: {key: row.get(key) for key in ("setup_seconds", "calls", "timings")}
        for name, row in (data.get("phase04") or {}).items()
        if isinstance(row, dict)
    }
    return {
        "version": "v3-phase06-1",
        "engineering": {
            "comparison_fixture": run_fixture(),
            "review_probe": run_probe(),
            "production_smoke": smoke_summary,
            "phase04_historical_synthetic_spans": historical,
            "diagnostics": {k: v for k, v in diagnostics.items() if k != "competitors"},
        },
        "matched": matched
        or {
            "quality_verdict": "untested",
            "doubling_demonstrated": False,
            "reason": "No independently sealed and reviewed panel or matched arms.",
        },
        "exploratory": diagnostics["competitors"],
    }


def render(report: JsonObject) -> str:
    matched = report["matched"]
    diagnostics = report["engineering"]["diagnostics"]
    lines = [
        "# Phase 06 evaluation",
        "",
        "## Matched V2/V3",
        "",
        f"Quality — **{matched['quality_verdict']}**.",
        "",
    ]
    if "reason" in matched:
        lines.append(matched["reason"])
    lines.extend(["", "| Dimension | V2 | V3 | Verdict |", "|---|---|---|---|"])

    def show(value: object) -> str:
        if value is None:
            return "unknown"
        if isinstance(value, dict) and "denominator" in value:
            return (
                f"{value['yes']}/{value['denominator']} (unknown {value['unknown']})"
                if value["denominator"]
                else "unknown"
            )
        if isinstance(value, dict) and {"yes", "no", "unknown"} <= value.keys():
            return f"yes {value['yes']}, no {value['no']}, unknown {value['unknown']}"
        if isinstance(value, dict) and "verified_study_claims" in value:
            return (
                f"{value['verified_study_claims']} study-claim pairs, "
                f"{value['qualifying_work_claims_unknown_lineage']} unknown lineage"
            )
        return str(value)

    def row(
        label: str, values: tuple[object, object] | None = None, verdict: str = "untested"
    ) -> None:
        a, b = values if values is not None else (None, None)
        lines.append(f"| {label} | {show(a)} | {show(b)} | {verdict} |")

    scores = matched.get("scores")
    summaries = matched.get("quality_summary") or (None, None)
    row(
        "Useful findings per claim",
        (scores["baseline_mean_bounds"], scores["candidate_mean_bounds"]) if scores else None,
        matched["quality_verdict"],
    )
    for label, axis in (
        ("Quote accuracy", "quote"),
        ("Attribution", "attribution"),
        ("Interpretation", "interpretation"),
        ("Qualifications", "qualifications"),
        ("Numerics", "numbers"),
        ("Causality", "causality"),
        ("Claim fit", "claim_fit"),
        ("Distinct result", "distinct_result"),
    ):
        vals = [s["finding_axes"].get(axis) if s else None for s in summaries]
        row(
            label,
            vals,
            "inconclusive" if all(v is not None for v in vals) else "untested",
        )
    for label, axis in (
        ("Appropriate abstention", "appropriate_abstention"),
        ("Confident errors", "incorrect_confident_conclusion"),
    ):
        vals = [s["claim"].get(axis) if s else None for s in summaries]
        row(
            label,
            vals,
            "inconclusive" if all(v is not None for v in vals) else "untested",
        )
    row(
        "Source quality",
        [s["source_quality"] if s else None for s in summaries],
        "inconclusive" if all(summaries) else "untested",
    )
    coverage = scores.get("study_coverage") if scores else None
    row(
        "Independent study coverage",
        [coverage["baseline"], coverage["candidate"]] if coverage else None,
        "inconclusive" if coverage else "untested",
    )
    row(
        "Failures and timeouts",
        [scores["baseline"]["failures"], scores["candidate"]["failures"]] if scores else None,
        "inconclusive" if scores else "untested",
    )
    timing = matched.get("timing", {}).get("groups", {})
    comparisons = matched.get("timing", {}).get("comparisons", {})
    for label, metric in (
        ("Runtime through settlement and drain", "elapsed_seconds"),
        ("Time to first useful finding", "first_useful_seconds"),
    ):
        if not timing:
            row(label)
        else:
            for condition in sorted({key.rsplit("/", 1)[0] for key in timing}):
                values = [
                    timing.get(f"{condition}/{arm}", {}).get(metric, {}).get("median")
                    for arm in ("v2", "v3")
                ]
                status = comparisons.get(condition, {}).get("status", "untested")
                row(f"{label} ({condition}, median s)", values, status)
    for label, field in (
        ("Model spending USD", "model_usd"),
        ("External spending USD", "external_usd"),
    ):
        spend = matched.get("spend", {}).get(field)
        row(
            label,
            [spend["baseline"], spend["candidate"]] if spend else None,
            "inconclusive" if spend else "untested",
        )
    lines.append("")
    if "scores" in matched:
        scores = matched["scores"]
        lines.extend(
            [
                "| Measure | V2 | V3 |",
                "|---|---|---|",
                f"| Mean useful findings, bounds | {scores['baseline_mean_bounds']} | "
                f"{scores['candidate_mean_bounds']} |",
                f"| Failed or timed out | {scores['baseline']['failures']} | "
                f"{scores['candidate']['failures']} |",
                f"| Missing inventories | {scores['baseline']['missing']} | "
                f"{scores['candidate']['missing']} |",
            ]
        )
        lines.append(
            f"\nPaired difference bounds {scores['difference_bounds']}; "
            f"ratio bounds {scores['ratio_bounds']}."
        )
        lines.append(
            f"\nMatched spend {matched['matched_spend']}; verified controls and builds "
            f"{matched['provenance_and_controls_verified']}."
        )
        for field, row in matched["spend"].items():
            lines.append(
                f"\n{field} — V2 {row['baseline']}, V3 {row['candidate']}, "
                f"matched {row['matched']}."
            )
    else:
        lines.append(
            "Readiness requires independently signed panel and arm receipts, "
            "matched builds and controls, complete realized spend, "
            "and blinded independent human judgments."
        )
    lines.extend(
        [
            "",
            "## Engineering diagnostics",
            "",
            "Synthetic comparison and fault injection exercise the mechanics only. "
            "They cannot establish human-rated quality or a live timing goal.",
            "",
        ]
    )
    probe = report["engineering"]["review_probe"]
    lines.append(
        f"Review fault probes: {len(probe['faults'])}. Independent human accuracy remains untested."
    )
    smoke = report["engineering"].get("production_smoke")
    if smoke:
        a, b = smoke["arms"]["v2"], smoke["arms"]["v3"]
        lines.append(
            f"Shared synthetic production smoke released V2 {a['released']} "
            f"and V3 {b['released']}. "
            "Adapters and controls differ. Its timings cannot establish a matched advantage."
        )
        lines.append(
            f"Single fixture pipeline times were {a['wall_seconds']:.2f} s for V2 and "
            f"{b['wall_seconds']:.2f} s for V3. These exclude process startup. "
            "The smoke artifact records outputs, simulated budgets and call counts."
        )
    lines.extend(
        [
            "",
            "## Readiness",
            "",
            "The offline checks support controlled live testing once an independent panel, "
            "matched access and explicit spending authorization are in place. "
            "Research superiority and the product runtime goals remain untested "
            + "without eligible observations.",
        ]
    )
    # Render only once; the diagnostic renderer also contains the exploratory section.
    lines.extend(["", render_diagnostics({**diagnostics, "competitors": report["exploratory"]})])
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostics", type=Path, help="authorized offline diagnostic JSON")
    parser.add_argument("--output", type=Path, help="new directory for report.json and report.md")
    parser.add_argument("--private", type=Path, help="private signed input directory")
    parser.add_argument("--panel-sha256")
    parser.add_argument("--arms-sha256")
    parser.add_argument("--public-key", type=Path)
    args = parser.parse_args()
    if args.private and not all((args.panel_sha256, args.arms_sha256, args.public_key)):
        parser.error("private inputs require independently trusted hashes and public key")
    if not args.private and any((args.panel_sha256, args.arms_sha256, args.public_key)):
        parser.error("custody options require --private")
    data = json.loads(args.diagnostics.read_bytes()) if args.diagnostics else {}
    matched = None
    if args.private:
        from evaluations.v3_private_inputs_v1 import run_private

        matched = run_private(
            args.private,
            trusted_panel_sha256=args.panel_sha256,
            trusted_arms_sha256=args.arms_sha256,
            public_key=args.public_key,
        )
    report = build(data, matched)
    encoded = json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "report.json").write_text(encoded)
        (args.output / "report.md").write_text(render(report))
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
