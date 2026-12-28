"""Versioned, descriptive diagnostics. Missing measurements never become zero.

Inputs are offline records, never provider credentials or live transports. See
docs/verification/v3-phase06-diagnostics.md for the record format.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any

JsonObject = dict[str, Any]

VERSION = "v3-diagnostics-1"
MIXES = ("original", "exa_web_publications", "exa_web_publications_scholar")
CAPTURES = ("full_text", "abstract_only", "unusable", "not_attempted", "unknown")


def number(value: object) -> int | float | None:
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("expected a finite nonnegative measurement")
    return value


def money(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid spend") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("invalid spend")
    return amount


def distribution(values: Sequence[int | float | None]) -> JsonObject:
    known = sorted(number(v) for v in values if v is not None)
    return {
        "n": len(known),
        "missing": len(values) - len(known),
        "median": median(known) if known else None,
        "p95": known[math.ceil(0.95 * len(known)) - 1] if known else None,
    }


def timing_report(rows: Sequence[JsonObject]) -> JsonObject:
    groups = defaultdict(list)
    for row in rows:
        if row["condition"] not in ("cold", "warm") or row["arm"] not in ("v2", "v3"):
            raise ValueError("invalid timing arm or condition")
        if row["origin"] not in ("observed", "synthetic", "replay"):
            raise ValueError("invalid timing origin")
        groups[(row["origin"], row["condition"], row["arm"])].append(row)
    metrics = (
        "elapsed_seconds",
        "first_admitted_seconds",
        "first_useful_seconds",
        "peak_tree_bytes",
        "installed_bytes",
        "cpu_seconds",
        "transient_bytes",
        "persistent_growth_bytes",
        "worker_wait_seconds",
    )
    result = {}
    for (origin, condition, arm), items in sorted(groups.items()):
        result[f"{origin}/{condition}/{arm}"] = {
            "runs": len(items),
            "settled_and_drained": sum(r.get("settled_and_drained") is True for r in items),
            "failed_or_timed_out": sum(r.get("status") in ("failed", "timeout") for r in items),
            "missing_status": sum(r.get("status") is None for r in items),
            **{m: distribution([r.get(m) for r in items]) for m in metrics},
        }
    comparisons = {}
    for origin in ("observed", "synthetic", "replay"):
        for condition in ("cold", "warm"):
            a = groups.get((origin, condition, "v2"), [])
            b = groups.get((origin, condition, "v3"), [])
            if not a and not b:
                continue

            def index(items: Sequence[JsonObject]) -> dict[str, JsonObject]:
                indexed = {}
                for r in items:
                    key = r.get("pair_id")
                    if not key or key in indexed:
                        raise ValueError("missing or duplicate timing pair ID")
                    indexed[key] = r
                return indexed

            ai, bi = index(a), index(b)
            matched = (
                bool(ai)
                and ai.keys() == bi.keys()
                and all(
                    ai[k].get("host_id")
                    and ai[k].get("host_id") == bi[k].get("host_id")
                    and ai[k].get("host_os") == bi[k].get("host_os") == "Darwin"
                    and ai[k].get("build_id")
                    and bi[k].get("build_id")
                    and ai[k].get("comparison_id")
                    and ai[k].get("comparison_id") == bi[k].get("comparison_id")
                    and ai[k].get("controls_verified") is True
                    and bi[k].get("controls_verified") is True
                    and ai[k].get("status") in ("completed", "failed", "timeout")
                    and bi[k].get("status") in ("completed", "failed", "timeout")
                    and ai[k].get("settled_and_drained") is True
                    and bi[k].get("settled_and_drained") is True
                    and ai[k].get("elapsed_seconds") is not None
                    and bi[k].get("elapsed_seconds") is not None
                    for k in ai
                )
            )
            checks = {
                "status": "inconclusive",
                "median_ratio": None,
                "peak_added_bytes": None,
                "installed_delta_bytes": None,
            }
            alternating = (
                bool(ai)
                and all(
                    ai[k].get("family_index") is not None
                    and ai[k].get("family_index") == bi[k].get("family_index")
                    and type(ai[k]["family_index"]) is int
                    and ai[k]["family_index"] >= 0
                    and ai[k].get("arm_order") == bi[k].get("arm_order")
                    and ai[k].get("arm_order")
                    == (["v2", "v3"] if ai[k]["family_index"] % 2 == 0 else ["v3", "v2"])
                    for k in ai
                    if k in bi
                )
                and ai.keys() == bi.keys()
            )
            sufficient = (
                matched
                and alternating
                and len(ai) >= 2
                and {ai[k]["family_index"] % 2 for k in ai} == {0, 1}
                and len({ai[k]["family_index"] for k in ai}) >= 2
                and len({tuple(ai[k]["arm_order"]) for k in ai}) == 2
                and all(
                    len({r["build_id"] for r in items}) == 1
                    and len({r["host_id"] for r in items}) == 1
                    for items in (a, b)
                )
            )
            checks["alternating_order"] = alternating
            checks["sufficient_comparable_repeats"] = sufficient
            checks["complete_measurements"] = bool(a and b) and all(
                r.get(m) is not None for r in a + b for m in metrics
            )
            gate_measurements = all(
                r.get(m) is not None
                for r in a + b
                for m in ("elapsed_seconds", "peak_tree_bytes", "installed_bytes")
            )
            if sufficient:
                ma = median(number(r["elapsed_seconds"]) for r in a)
                mb = median(number(r["elapsed_seconds"]) for r in b)
                checks["median_ratio"] = mb / ma if ma else None
                for metric, dest in (
                    ("peak_tree_bytes", "peak_added_bytes"),
                    ("installed_bytes", "installed_delta_bytes"),
                ):
                    if all(r.get(metric) is not None for r in a + b):
                        checks[dest] = max(number(r[metric]) for r in b) - max(
                            number(r[metric]) for r in a
                        )
                # Offline measurements cannot establish live product performance.
                if origin != "observed":
                    checks["status"] = "inconclusive"
                else:
                    gates = [
                        None if checks["median_ratio"] is None else checks["median_ratio"] <= 1.25,
                        None
                        if checks["peak_added_bytes"] is None
                        else checks["peak_added_bytes"] < 500_000_000,
                        None
                        if checks["installed_delta_bytes"] is None
                        else checks["installed_delta_bytes"] < 250_000_000,
                    ]
                    checks["status"] = (
                        "regressed"
                        if False in gates
                        else "inconclusive"
                        if None in gates or not gate_measurements
                        else "demonstrated"
                    )
            comparisons[f"{origin}/{condition}"] = {
                "paired_complete": matched,
                "v2_runs": len(a),
                "v3_runs": len(b),
                **checks,
            }
    return {
        "groups": result,
        "comparisons": comparisons,
        "runs": [
            {
                k: r.get(k)
                for k in (
                    "origin",
                    "condition",
                    "arm",
                    "pair_id",
                    "host_id",
                    "host_os",
                    "build_id",
                    "comparison_id",
                    "controls_verified",
                    "family_index",
                    "arm_order",
                    "status",
                    "settled_and_drained",
                    *metrics,
                    "model_usd",
                    "external_usd",
                    "estimated_external_usd",
                    "unmeasured_calls",
                    "promotional_credits_usd",
                    "missing_fees",
                )
            }
            for r in rows
        ],
        "product_goals_minutes": {
            "quick": [2, 3],
            "standard": [4, 6],
            "thorough": [8, 12],
        },
        "product_goal_status": "untested",
    }


def trial_report(trial: JsonObject) -> JsonObject:
    if trial["origin"] not in ("observed", "synthetic", "replay"):
        raise ValueError("invalid trial origin")
    arms = trial.get("arms", {})
    if any(k not in MIXES for k in arms):
        raise ValueError("unknown provider mix")
    results = {}
    sets = {}
    for mix, arm in arms.items():
        providers = {p: set(ids) for p, ids in arm.get("providers", {}).items()}
        union = set().union(*providers.values()) if providers else set()
        sets[mix] = union
        works = arm.get("works", {})
        if set(works) - union:
            raise ValueError("work outside discovery union")
        for work in works.values():
            if work.get("relevant") is not None and type(work["relevant"]) is not bool:
                raise ValueError("invalid relevance")
            if work.get("capture", "unknown") not in CAPTURES:
                raise ValueError("invalid capture state")
        overlap = {
            p: {q: len(ids & other) for q, other in providers.items() if q != p}
            for p, ids in providers.items()
        }
        unique_relevant = {
            p: sum(
                works.get(i, {}).get("relevant") is True
                for i in ids - set().union(*(s for q, s in providers.items() if q != p))
            )
            for p, ids in providers.items()
        }
        captures = {
            state: sum(works.get(i, {}).get("capture", "unknown") == state for i in union)
            for state in CAPTURES
        }
        study_ids = {
            w["study_id"] for w in works.values() if w.get("study_id") and w.get("relevant") is True
        }
        findings = arm.get("useful_findings")
        if findings is not None and (type(findings) is not int or findings < 0):
            raise ValueError("invalid useful finding count")
        model, external = money(arm.get("model_usd")), money(arm.get("external_usd"))
        cost = model + external if model is not None and external is not None else None
        results[mix] = {
            "candidate_count": len(union),
            "provider_overlap": overlap,
            "unique_relevant_by_provider": unique_relevant,
            "known_relevant": sum(w.get("relevant") is True for w in works.values()),
            "unknown_relevance": sum(works.get(i, {}).get("relevant") is None for i in union),
            "capture_counts": captures,
            "relevant_verified_studies": len(study_ids),
            "relevant_unknown_lineage": sum(
                w.get("relevant") is True and not w.get("study_id") for w in works.values()
            ),
            "losses_by_reason": arm.get("losses_by_reason"),
            "provider_exposure": arm.get("provider_exposure"),
            "useful_findings": findings,
            "model_usd": str(model) if model is not None else None,
            "external_usd": str(external) if external is not None else None,
            "estimated_external_usd": str(money(arm["estimated_external_usd"]))
            if arm.get("estimated_external_usd") is not None
            else None,
            "unmeasured_calls": arm.get("unmeasured_calls"),
            "promotional_credits_usd": (
                str(money(arm["promotional_credits_usd"]))
                if arm.get("promotional_credits_usd") is not None
                else None
            ),
            "missing_fees": arm.get("missing_fees"),
            "useful_per_realized_usd": str(Decimal(findings) / cost)
            if findings is not None
            and cost
            and not arm.get("unmeasured_calls")
            and arm.get("unmeasured_calls") == 0
            and arm.get("missing_fees") is False
            and arm.get("promotional_credits_usd") is not None
            and money(arm["promotional_credits_usd"]) == 0
            else None,
            "first_result_seconds": number(arm.get("first_result_seconds")),
            "status": arm.get("status", "unknown"),
        }
    discovery = {}
    for base, candidate in zip(MIXES, MIXES[1:], strict=False):
        if base in sets and candidate in sets:
            added = sets[candidate] - sets[base]
            removed = sets[base] - sets[candidate]
            cw, bw = arms[candidate].get("works", {}), arms[base].get("works", {})
            discovery[f"{base}->{candidate}"] = {
                "added": len(added),
                "removed": len(removed),
                "added_known_relevant": sum(cw.get(i, {}).get("relevant") is True for i in added),
                "added_unknown_relevance": sum(
                    cw.get(i, {}).get("relevant") is None for i in added
                ),
                "removed_known_relevant": sum(
                    bw.get(i, {}).get("relevant") is True for i in removed
                ),
                "removed_unknown_relevance": sum(
                    bw.get(i, {}).get("relevant") is None for i in removed
                ),
                "exposure_complete": bool(
                    arms[base].get("provider_exposure") and arms[candidate].get("provider_exposure")
                ),
            }
    ranking = []
    for comparison in trial.get("ranking_comparisons", []):
        left, right = comparison["left"], comparison["right"]
        union_a, union_b = left.get("candidate_union"), right.get("candidate_union")
        frozen = (
            union_a is not None
            and union_b is not None
            and set(union_a) == set(union_b)
            and bool(left.get("capture_digest"))
            and left.get("capture_digest") == right.get("capture_digest")
        )
        for arm in (left, right):
            order = arm.get("order", [])
            if len(order) != len(set(order)) or (
                arm.get("candidate_union") is not None and set(order) - set(arm["candidate_union"])
            ):
                raise ValueError("invalid ranking order")
        ranking.append(
            {
                "name": comparison["name"],
                "same_candidates_and_captures": frozen,
                "left_order": left.get("order") if frozen else None,
                "right_order": right.get("order") if frozen else None,
                "status": "inconclusive" if frozen else "untested",
            }
        )
    return {
        "case": trial["case"],
        "origin": trial["origin"],
        "arms": results,
        "discovery_changes": discovery,
        "ranking_controls": ranking,
        "recovery_comparisons": recovery_report(trial.get("recovery_comparisons", [])),
    }


def recovery_report(comparisons: Sequence[JsonObject]) -> list[JsonObject]:
    results = []
    for c in comparisons:
        a, b = c["left"], c["right"]
        same = (
            a.get("candidate_union") is not None
            and b.get("candidate_union") is not None
            and set(a["candidate_union"]) == set(b["candidate_union"])
        )
        results.append(
            {
                "name": c["name"],
                "same_candidates": same,
                "left_capture_counts": a.get("capture_counts") if same else None,
                "right_capture_counts": b.get("capture_counts") if same else None,
                "status": "inconclusive" if same else "untested",
            }
        )
    return results


def competitor_report(rows: Sequence[JsonObject]) -> list[JsonObject]:
    results = []
    for row in rows:
        if row.get("authorized") is not True:
            raise ValueError("competitor observation requires authorization")
        if not all(row.get(k) for k in ("tool", "question", "access_level", "date")):
            raise ValueError("missing competitor observation provenance")
        positions = row.get("positions")
        if positions is not None and not isinstance(positions, list):
            raise ValueError("invalid visible result order")
        results.append(
            {
                k: row.get(k)
                for k in (
                    "tool",
                    "question",
                    "access_level",
                    "date",
                    "limit",
                    "positions",
                    "coverage",
                    "uncertainty",
                    "elapsed_seconds",
                    "cost_usd",
                    "origin",
                    "useful_independent_sources",
                    "quote_fidelity",
                    "origin",
                )
            }
        )
    return {
        "status": "inconclusive" if results else "untested",
        "observations": results,
    }


def phase04_report(data: JsonObject | None) -> JsonObject:
    if not data:
        return {"status": "untested", "origin": "synthetic", "runs": {}}
    runs = data if "before" in data or "after" in data else {"record": data}
    fields = (
        "wall_seconds",
        "first_admission_seconds",
        "post_transport_drain_seconds",
        "peak_transport",
        "admitted",
        "completed_sources",
        "released",
    )
    summaries = {
        name: {key: run.get(key) for key in fields}
        for name, run in runs.items()
        if isinstance(run, dict)
    }
    before, after = summaries.get("before", {}), summaries.get("after", {})
    delta = {}
    for key in (
        "wall_seconds",
        "first_admission_seconds",
        "post_transport_drain_seconds",
    ):
        if before.get(key) is not None and after.get(key) is not None:
            delta[key] = number(after[key]) - number(before[key])
    return {
        "status": "inconclusive",
        "origin": "synthetic",
        "runs": summaries,
        "after_minus_before": delta,
    }


def build_diagnostics(data: JsonObject) -> JsonObject:
    return {
        "version": VERSION,
        "timing": timing_report(data.get("timing_runs", [])),
        "provider_trials": [trial_report(t) for t in data.get("provider_trials", [])],
        "competitors": competitor_report(data.get("competitors", [])),
        "phase04_context": phase04_report(data.get("phase04")),
        "limitations": [
            "Phase 04 synthetic timing is context only.",
            "Provider recall requires independently judged relevant works and exposure "
            + "to each provider.",
            "Missing fees and unmeasured calls prevent realized cost comparisons.",
        ],
    }


def render_diagnostics(report: JsonObject) -> str:
    def show(value: object) -> str:
        return "unknown" if value is None else str(value)

    lines = ["## Engineering diagnostics", ""]
    comparisons = report["timing"]["comparisons"]
    if not comparisons:
        lines.append("Timing: **untested**. No comparable runs supplied.")
    for name, row in comparisons.items():
        lines.append(
            f"- {name} — **{row['status']}**. Median ratio {show(row['median_ratio'])}, "
            f"added peak bytes {show(row['peak_added_bytes'])}, installed delta "
            f"{show(row['installed_delta_bytes'])}. Complete pairs {row['paired_complete']}."
        )
    if report["timing"]["groups"]:
        lines.extend(
            [
                "",
                "| Timing group | Runs | Median s | p95 s | First admitted median s | "
                + "First useful median s |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for name, row in report["timing"]["groups"].items():
            vals = [
                row["runs"],
                row["elapsed_seconds"]["median"],
                row["elapsed_seconds"]["p95"],
                row["first_admitted_seconds"]["median"],
                row["first_useful_seconds"]["median"],
            ]
            lines.append("| " + name + " | " + " | ".join(map(show, vals)) + " |")
    context = report["phase04_context"]
    if context["runs"]:
        lines.extend(
            [
                "",
                "Phase 04 synthetic timing context",
                "",
                "| Run | Wall s | First admission s | Drain s | Admitted |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for name, run in context["runs"].items():
            vals = [
                run.get(k)
                for k in (
                    "wall_seconds",
                    "first_admission_seconds",
                    "post_transport_drain_seconds",
                    "admitted",
                )
            ]
            lines.append("| " + name + " | " + " | ".join(map(show, vals)) + " |")
    if report["provider_trials"]:
        for trial in report["provider_trials"]:
            lines.extend(
                [
                    "",
                    f"### {trial['case']} ({trial['origin']})",
                    "",
                    "| Mix | Candidates | Known relevant | Unknown relevance | Full text | "
                    + "Abstract only | Unusable | Verified studies | Useful/USD | First result s |",
                    "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
                ]
            )
            for mix, arm in trial["arms"].items():
                cap = arm["capture_counts"]
                vals = [
                    arm["candidate_count"],
                    arm["known_relevant"],
                    arm["unknown_relevance"],
                    cap["full_text"],
                    cap["abstract_only"],
                    cap["unusable"],
                    arm["relevant_verified_studies"],
                    arm["useful_per_realized_usd"],
                    arm["first_result_seconds"],
                ]
                lines.append("| " + mix + " | " + " | ".join(map(show, vals)) + " |")
            for mix, arm in trial["arms"].items():
                lines.append("")
                lines.append(
                    f"{mix} — model USD {show(arm['model_usd'])}, external USD "
                    f"{show(arm['external_usd'])}, estimated external USD "
                    f"{show(arm['estimated_external_usd'])}, unmeasured calls "
                    f"{show(arm['unmeasured_calls'])}."
                )
                lines.append(
                    f"Provider overlap {arm['provider_overlap']}, unique relevant "
                    f"{arm['unique_relevant_by_provider']}, losses "
                    f"{show(arm['losses_by_reason'])}."
                )
            for change, data in trial["discovery_changes"].items():
                lines.append(
                    f"- Discovery {change} — {data['added']} added, "
                    f"{data['removed']} removed, "
                    f"{data['added_known_relevant']} known relevant added, "
                    f"{data['added_unknown_relevance']} unknown added."
                )
            for row in trial["ranking_controls"]:
                lines.append(
                    f"- Ranking {row['name']} — **{row['status']}**, "
                    f"same candidates and captures {row['same_candidates_and_captures']}."
                )
            for row in trial["recovery_comparisons"]:
                lines.append(
                    f"- Recovery {row['name']} — **{row['status']}**, "
                    f"same candidates {row['same_candidates']}."
                )
    else:
        lines.extend(["", "Provider diagnostics: **untested**. No trials supplied."])
    lines.extend(
        [
            "",
            "## Exploratory research tools",
            "",
            f"**{report['competitors']['status']}**. "
            f"{len(report['competitors']['observations'])} authorized observations.",
        ]
    )
    for row in report["competitors"]["observations"]:
        lines.append(
            f"- {row['tool']} ({row['date']}, {row['access_level']}) — "
            f"independent sources {show(row['useful_independent_sources'])}, "
            f"quote fidelity {show(row['quote_fidelity'])}, "
            f"coverage {show(row['coverage'])}, uncertainty {show(row['uncertainty'])}, "
            f"elapsed seconds {show(row['elapsed_seconds'])}, cost USD {show(row['cost_usd'])}."
        )
    lines.extend(
        [
            "",
            "Phase 04 timings are synthetic context. Quick 2–3, Standard 4–6 and "
            + "Thorough 8–12 minutes remain untested product goals.",
        ]
    )
    return "\n".join(lines) + "\n"
