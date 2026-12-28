import type { RunSnapshot } from "@/lib/api";

const evidenceLabels = {
  strong: "Strong evidence",
  partial: "Partial evidence",
  conflicting: "Conflicting evidence",
  insufficient: "Insufficient evidence",
};

const reviewLabels = {
  not_requested: "Independent review has not been requested",
  pending: "Independent review pending",
  passed: "Independent review passed",
  failed: "Independent review failed",
  unavailable: "Independent review unavailable",
  unreviewed: "Independent review not recorded",
};

export function V3EvidenceStatus({ evidence, reviewStatus, reviewIssues }: {
  evidence: NonNullable<RunSnapshot["v3_metrics"]>["evidence_status"] | undefined;
  reviewStatus: RunSnapshot["v3_review_status"];
  reviewIssues: RunSnapshot["v3_review_issues"];
}) {
  if (!evidence) return null;
  const gaps = evidence.gaps.filter((gap) => evidence.unresolved_gap_ids.includes(gap.gap_id));
  const review = reviewStatus ?? "unreviewed";
  return (
    <section className="v3-evidence-status" aria-label="Evidence assessment">
      <h3>Evidence assessment</h3>
      <p><strong>{evidenceLabels[evidence.status]}</strong> · {reviewLabels[review]}</p>
      {evidence.unsearched_directions.length > 0 && (
        <p>Unsearched directions · {evidence.unsearched_directions.join(", ")}</p>
      )}
      {gaps.length > 0 && (
        <details>
          <summary>Unresolved components ({gaps.length})</summary>
          <ul>{gaps.map((gap) => (
            <li key={gap.gap_id}>
              {gap.component} · {gap.direction}
              {gap.judgment && <p>{gap.judgment.coverage} · {gap.judgment.rationale}</p>}
            </li>
          ))}</ul>
        </details>
      )}
      {!!reviewIssues?.length && (
        <details>
          <summary>Review details</summary>
          <ul>{reviewIssues.map((issue, index) => <li key={index}>{issue.replaceAll("_", " ")}</li>)}</ul>
        </details>
      )}
    </section>
  );
}
