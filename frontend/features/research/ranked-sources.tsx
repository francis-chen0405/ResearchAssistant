import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { researchApi, type RunSnapshot } from "@/lib/api";
import type { ApiSchemas } from "@/lib/generated/api-contracts";
import { safeWebUrl } from "../results/source-leads";
import { understandableV3Stop } from "../shared/presentation";
import { V3EvidenceStatus } from "../results/v3-status";

type Page = ApiSchemas["V3Page"];
type Row = ApiSchemas["V3Row"];
type Scope = "live" | "all" | "trail";
type Props = {
  runId: string;
  database: string;
  watching: boolean;
  final?: boolean;
  paused?: boolean;
  releaseHash?: string | null;
};
const axes = ["Entailment", "Evidence quality", "Relevance", "Directness", "Quote usefulness"];

export function ResearchCounts({ snapshot, showStop = true }: { snapshot: RunSnapshot; showStop?: boolean }) {
  const data = snapshot.v3_metrics;
  if (!data) return null;
  const budget = data.budget;
  return (
    <section className="v3-counts">
      <V3EvidenceStatus evidence={data.evidence_status} reviewStatus={snapshot.v3_review_status} reviewIssues={snapshot.v3_review_issues} />
      <p>
        {data.rounds ? `Round ${data.rounds} of 6` : "Round unassigned"} · {data.actions} actions ·{" "}
        {data.logical_searches} searches · {data.physical_attempts} attempts
      </p>
      <p>
        {data.analyzed_sources} analyzed sources · {data.admitted_findings} admitted findings · {data.quotes}{" "}
        quotes · Confirmed studies {data.confirmed_studies ?? "unavailable"}
      </p>
      <p>
        {data.pending_groups} pending groups · {data.captures} captures · Screened references{" "}
        {data.screened_references ?? "unavailable"}
      </p>
      {showStop && data.stop && (
        <p>
          {understandableV3Stop(data.stop)}
          {data.stop.reason === "budget" && data.timeline?.review_token_shortfall &&
            ` · ${data.timeline.review_token_shortfall.toLocaleString()} tokens short at Director briefing`}
        </p>
      )}
      <details>
        <summary>Usage and provider balances</summary>
        {budget.balances
          .filter((b) => !b.resource.startsWith("source/"))
          .map((b) => (
            <p key={b.resource}>
              <strong>{b.resource}</strong> · Projected {b.forecast} · Held {b.held} · Committed{" "}
              {b.committed} · Known spent {b.spent} · Remaining {b.remaining}
            </p>
          ))}
        <p>
          Unresolved {budget.unresolved.length} · Unmeasured {budget.unmeasured.length}
        </p>
      </details>
    </section>
  );
}

const sourceStatus: Record<string, string> = {
  review_needed: "Needs review",
  analyzed: "Analysis available",
  screening_pending: "Waiting for an initial review",
  capture_pending: "Waiting for source text",
  extraction_pending: "Waiting for evidence extraction",
  analysis_pending: "Waiting for analysis",
};

const accessLabels: Record<string, string> = {
  full_text: "Full text available",
  abstract_only: "Abstract only",
  excerpt_only: "Excerpt only",
  unavailable: "Original unavailable",
};

const exclusionReasons: Record<string, string> = {
  ineligible_basis: "The passage does not establish an eligible outcome",
  low_quality: "The evidence quality was below the admission threshold",
  low_fit: "The finding did not sufficiently address the claim",
  qualification_required: "A material qualification was required",
  missing_qualification: "A required qualification was missing",
  unverified_attribution: "The source attribution could not be verified",
  unsupported_causation: "The passage did not establish causation",
  scope_mismatch: "The finding exceeded the source's scope",
  projection_lost: "The finding did not preserve the distinction between projection and observation",
  absence_only: "The passage only established an absence of evidence",
  table_association: "The table values could not be reliably associated",
  table_qualification: "A table qualification was missing",
  numeric_mismatch: "The numbers did not match the source passage",
  period_mismatch: "The time period did not match the source passage",
  unsafe_occurrence: "The quotation could not be verified against the source",
  binding_mismatch: "The assessment could not be bound to the source",
  projection_mismatch: "The saved finding could not be revalidated",
  foreign_finding: "The assessment did not match a supplied candidate",
  duplicate_id: "The assessment included duplicate decisions for this candidate",
  invalid_assessment: "The assessment did not pass validation",
  missing_assessment: "No assessment was returned for this candidate",
  unsupplied_gap: "The assessment referred to a gap that was not supplied",
};

function readableRelationship(value: string) {
  switch (value) {
    case "supports": return "Supports the claim";
    case "challenges": return "Challenges the claim";
    case "qualifies": return "Adds a qualification";
    default: return "Relationship unresolved";
  }
}

function Work({ row, copying, live, onReview }: { row: Row; live: boolean; copying: (delta: number) => void; onReview?: () => void }) {
  const [notice, setNotice] = useState("");
  const url = row.url && safeWebUrl(row.url);
  const label = (value: string) => value.replaceAll("_", " ");
  const direction = (value: string) => live && value === "support" ? "Supporting"
    : live && value === "challenge" ? "Challenging" : label(value);
  const ranks = row.rankings ?? [];
  const title = row.title || url || "Saved source";
  async function copy(text: string) {
    copying(1);
    try {
      await navigator.clipboard.writeText(text);
      setNotice("Quote copied.");
    } catch {
      setNotice("Copy unavailable. Select the quote to copy it.");
    } finally {
      copying(-1);
    }
  }
  return (
    <article
      className="live-source-card"
      data-work-id={row.work_id}
      id={row.section === "trail" && row.audit_id ? `review-${encodeURIComponent(row.audit_id)}` : undefined}
      data-recommended={ranks.some((r) => r.recommended)}
    >
      <h3>
        {url ? (
          <a href={url} target="_blank" rel="noopener noreferrer">
            {title}
          </a>
        ) : (
          title
        )}
      </h3>
      <p>
        {[
          row.author,
          row.publisher,
          row.date,
          row.access && (accessLabels[row.access] || label(row.access)),
          row.partial ? "Analysis unfinished" : (live && sourceStatus[row.status]) || row.status.replaceAll("_", " "),
          row.reason && (exclusionReasons[row.reason] || label(row.reason)),
        ]
          .filter(Boolean)
          .join(" · ")}
      </p>
      {ranks.map((r) => (
        <p key={r.direction}>
          <strong>
            {direction(r.direction)} {live && r.position == null ? "Unranked" : `#${r.position ?? ""}`} · {r.score}/5
          </strong>{" "}
          {r.recommended && <small>Recommended</small>}
        </p>
      ))}
      {row.warnings?.map((w) => (
        <p key={w}>{w}</p>
      ))}
      {row.originals?.map((o) => (
        <p key={o.reporting_finding_id + o.original_finding_id}>
          {live ? "Linked to an original finding" : `Reported by ${o.reporting_finding_id} · Original ${o.original_finding_id}`}
          {[...o.discrepancies, ...o.incomplete].map((note) => " · " + label(note))}
        </p>
      ))}
      {row.section === "analyzed" && row.audit_id && onReview && (
        <p><a href={`#review-${encodeURIComponent(row.audit_id)}`} onClick={onReview}>Review withheld candidate</a></p>
      )}
      {row.audit_finding && row.audit_finding.quotes.length > 0 && (
        <details>
          <summary>{row.section === "promising" ? "Original passage" : "Unverified candidate"}</summary>
          <p>Only the original source text is shown.</p>
          {row.audit_finding.quotes.map((q) => (
            <figure key={q.role}>
              <figcaption>Source passage · {q.location || "Source text"} · characters {q.start}–{q.end}</figcaption>
              {q.before && <p>Context before · {q.before}</p>}
              <blockquote>{q.text}</blockquote>
              {q.after && <p>Context after · {q.after}</p>}
            </figure>
          ))}
        </details>
      )}
      {row.section === "analyzed" && (
        <details>
          <summary>Findings</summary>
          {ranks.map((r) => (
            <p key={r.direction}>
              {direction(r.direction)} · {r.axes.map((v, i) => axes[i] + " " + v).join(" · ")}
            </p>
          ))}
          {row.findings?.map((f) => (
            <section key={f.finding_id}>
              <strong>
                {live ? readableRelationship(f.relationship) : f.relationship} · {f.score}/5
              </strong>{" "}
              · {direction(f.direction)} search{f.placement && <> · {live ? f.placement : f.placement.replaceAll("_", " ")}</>}
              <p><strong>Assessment</strong> · {f.proposition}</p>
              {f.limitations.map((l) => (
                <p key={l}>{l}</p>
              ))}
              {f.quotes.map((q) => (
                <figure key={q.role}>
                  <figcaption>
                    {live ? `${q.role} quote` : q.role} · {q.location || "Source text"} · characters {q.start}–{q.end}
                  </figcaption>
                  {q.before && <p>Context before · {q.before}</p>}
                  <blockquote>{q.text}</blockquote>
                  {q.after && <p>Context after · {q.after}</p>}
                  <button type="button" onClick={() => void copy(q.text)}>
                    Copy quote
                  </button>
                </figure>
              ))}
            </section>
          ))}
          {live && row.originals?.map((o) => (
            <details key={o.reporting_finding_id + o.original_finding_id}>
              <summary>Finding identifiers</summary>
              <p>Reporting finding · {o.reporting_finding_id}</p>
              <p>Original finding · {o.original_finding_id}</p>
            </details>
          ))}
          <span role="status">{notice}</span>
        </details>
      )}
    </article>
  );
}

export function RankedSources(props: Props) {
  return <Inventory key={JSON.stringify([props.database, props.runId])} {...props} scope="live" />;
}

function Inventory({ runId, database, watching, paused, scope, final, releaseHash }: Props & { scope: Scope }) {
  const [page, setPage] = useState<Page>();
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  const [filter, setFilter] = useState("");
  const [extra, setExtra] = useState<Scope>();
  const root = useRef<HTMLElement>(null);
  const holds = useRef({ hover: false, copies: 0, touch: false });
  const anchor = useRef<{ id: string; top: number } | null>(null);
  useLayoutEffect(() => {
    const previous = anchor.current;
    anchor.current = null;
    if (!previous || !root.current) return;
    const node = Array.from(root.current.querySelectorAll<HTMLElement>("[data-work-id]")).find(
      (el) => el.dataset.workId === previous.id,
    );
    if (node) {
      const delta = node.getBoundingClientRect().top - previous.top;
      const scroller = root.current.closest("main");
      if (scroller && scroller.scrollHeight > scroller.clientHeight) scroller.scrollTop += delta;
      else window.scrollBy(0, delta);
    }
  }, [page]);
  useEffect(() => {
    if (paused) return;
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    let pending: Page | undefined;
    let revision: string | undefined;
    function flush() {
      const el = root.current;
      if (!pending || !el || signal.aborted) return;
      const selection = window.getSelection();
      if (
        el.querySelector(".ranked-list [data-work-id]") &&
        (holds.current.hover ||
          holds.current.touch ||
          holds.current.copies ||
          el.querySelector(".ranked-list")?.contains(document.activeElement) ||
          (selection &&
            !selection.isCollapsed &&
            (el.contains(selection.anchorNode) ||
              el.contains(selection.focusNode) ||
              selection.containsNode(el, true))))
      )
        return;
      const visible = Array.from(el.querySelectorAll<HTMLElement>("[data-work-id]")).find((node) => {
        const rect = node.getBoundingClientRect();
        return rect.bottom > 0 && rect.top < innerHeight;
      });
      if (visible)
        anchor.current = { id: visible.dataset.workId!, top: visible.getBoundingClientRect().top };
      setPage(pending);
      pending = undefined;
    }
    async function refresh() {
      let terminal = false;
      try {
        if (watching && document.hidden) return;
        const read = (cursor?: string) =>
          researchApi.rankedSources(runId, database, {
            scope,
            known: cursor ? undefined : revision,
            cursor,
            signal,
          });
        const first = await read();
        if (signal.aborted) return;
        if (
          first.run_id !== runId ||
          first.family !== "researchassistant-v3" ||
          (first.unchanged && first.revision !== revision)
        )
          throw Error("Source identity changed");
        if ((final && !first.released) || (releaseHash && first.release_sha256 !== releaseHash))
          throw Error("Release unavailable");
        if (!first.unchanged) {
          const items = [...first.items];
          let cursor = first.next_cursor;
          const seen = new Set<string>();
          while (cursor) {
            if (seen.has(cursor) || items.length >= first.total) throw Error("Invalid source window");
            seen.add(cursor);
            const next = await read(cursor);
            if (signal.aborted) return;
            if (
              next.family !== first.family ||
              next.run_id !== runId ||
              next.revision !== first.revision ||
              next.total !== first.total ||
              next.unchanged ||
              !next.items.length
            )
              throw Error("Stale source window");
            items.push(...next.items);
            cursor = next.next_cursor;
          }
          if (
            items.length !== first.total ||
            (scope === "live" && new Set(items.map((r) => r.work_id)).size !== items.length)
          )
            throw Error("Incomplete revision");
          pending = { ...first, items };
          revision = first.revision;
          flush();
        }
        terminal = ["completed", "cancelled", "failed", "blocked"].includes(first.status);
        setFailed(false);
      } catch {
        if (!signal.aborted) setFailed(true);
      } finally {
        if (!signal.aborted && watching && !terminal) timer = setTimeout(refresh, 2000);
      }
    }
    const batch = setInterval(flush, 150);
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
      clearInterval(batch);
    };
  }, [database, runId, watching, paused, scope, attempt, final, releaseHash]);
  useEffect(() => {
    if (scope !== "trail" || !page || !window.location?.hash.startsWith("#review-")) return;
    document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
  }, [page, scope]);
  const items = page?.items ?? [];
  const show = (row: Row, index: number) => (
    <Work
      key={scope === "live" ? row.work_id : row.section + (row.audit_id || row.work_id + index)}
      row={row}
      live={!final && scope === "live"}
      onReview={scope === "live" ? () => setExtra("trail") : undefined}
      copying={(delta) => {
        holds.current.copies += delta;
      }}
    />
  );
  return (
    <section
      aria-label={scope === "live" ? (final ? "Sources" : "Sources found so far") : scope}
      className="live-sources v3-sources"
      ref={root}
    >
      {scope === "live" && (
        <>
          <header>
            <h2>{final ? "Sources" : "Sources so far"}</h2>
            {(["all", "trail"] as const).map((s) => (
              <button
                key={s}
                type="button"
                aria-expanded={extra === s}
                onClick={() => setExtra(extra === s ? undefined : s)}
              >
                {s === "all" ? "All sources" : "Research trail"}
              </button>
            ))}
          </header>
          {extra && (
            <Inventory
              key={extra}
              runId={runId}
              database={database}
              scope={extra}
              releaseHash={releaseHash}
              watching={false}
            />
          )}
          {(final || paused || page?.released) && <p role="status">
            {page?.released ? "Released evidence" : paused ? "Last confirmed sources" : "Live evidence · No released brief"}
          </p>}
          {final && (
            <label>
              Relationship{" "}
              <select value={filter} onChange={(e) => setFilter(e.target.value)}>
                <option value="">All</option>
                {Array.from(
                  new Set(items.flatMap((r) => r.findings?.map((f) => f.relationship) ?? [])),
                ).map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </label>
          )}
        </>
      )}
      {failed && (
        <p role="status">
          {page ? "Showing the last confirmed sources." : "Sources temporarily unavailable."}{" "}
          <button type="button" onClick={() => retry((n) => n + 1)}>
            Retry
          </button>
        </p>
      )}
      <div
        className="ranked-list"
        onPointerMove={(e) => {
          holds.current.hover = e.pointerType === "mouse";
        }}
        onPointerLeave={() => {
          holds.current.hover = false;
          holds.current.touch = false;
        }}
        onPointerDown={() => {
          holds.current.touch = true;
        }}
        onPointerUp={() => {
          holds.current.touch = false;
        }}
        onPointerCancel={() => {
          holds.current.touch = false;
        }}
      >
        {scope === "live" ? (
          (["analyzed", "promising"] as const).map((section) => {
            const matches = items.filter(
              (r) =>
                r.section === section && (!filter || r.findings?.some((f) => f.relationship === filter)),
            );
            return (
              <section key={section} className="source-section" data-section={section}>
                <h2>{section === "analyzed" ? "Analyzed" : "Promising"}</h2>
                {matches.length ? (
                  final ? matches.map(show) : <div className="source-section-cards">{matches.map(show)}</div>
                ) : (
                  <p>{page ? "No matching sources." : "Loading…"}</p>
                )}
              </section>
            );
          })
        ) : items.length ? (
          items.map(show)
        ) : (
          <p>{page ? "No saved records." : "Loading…"}</p>
        )}
      </div>
    </section>
  );
}
