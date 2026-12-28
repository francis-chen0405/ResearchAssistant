import { motion } from "motion/react";
import { useEffect, useState } from "react";
import type { RunSnapshot } from "@/lib/api";
import { currentActivity, ResearchTimeline } from "./timeline";
import { Meter } from "@/components/ui";
import { Icon } from "@/components/icons";
import { CancelRun, ResearchRecovery, type ResearchRecoveryProps } from "./connection";
import { RankedSources } from "./ranked-sources";
import { LiveSourceShortlist } from "./live-sources";
import { formatCost, readableStage } from "../shared/presentation";
import { activitySentence, formatElapsed, phaseOf, phases } from "./phases";
import { ModelUsageDisclosure } from "../shared/model-usage";
import { V3EvidenceStatus } from "../results/v3-status";

function useElapsed(startedAt: number | null): string | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (startedAt === null) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);
  return startedAt === null ? null : formatElapsed(now - startedAt);
}

export function ProgressView({
  snapshot,
  startedAt = null,
  ...recovery
}: {
  snapshot: RunSnapshot;
  startedAt?: number | null;
} & ResearchRecoveryProps) {
  const metrics = snapshot.v3_metrics;
  const v3 = Boolean(metrics || snapshot.diagnostic_component === "v3-production" ||
    (!snapshot.v2_diagnostics && (snapshot.stage === "startup" ||
      (snapshot.classification === "starting" && startedAt !== null))));
  const activeRound = metrics?.timeline?.rounds.at(-1)?.number ?? metrics?.rounds;
  const current = phaseOf(snapshot.stage);
  const round = snapshot.current_research_round ?? 1;
  const connected = recovery.connection.state === "connected";
  const live = snapshot.worker_active !== false && connected;
  const ticking = useElapsed(live || !metrics ? startedAt : null);
  const elapsed = metrics && !live && startedAt != null && recovery.lastConfirmedAt != null
    ? formatElapsed(recovery.lastConfirmedAt - startedAt) : ticking;
  const spent = Number(snapshot.known_cost_subtotal_usd ?? 0);
  const cap = snapshot.cost_budget_limit_usd != null ? Number(snapshot.cost_budget_limit_usd) : null;
  const found = snapshot.supporting.candidates + snapshot.opposing.candidates;
  const read = snapshot.supporting.usable_snapshots + snapshot.opposing.usable_snapshots;
  const findings = snapshot.v2_diagnostics?.approved_evidence_records;
  const stopping = recovery.cancellation.state === "requested";
  const status = !connected ? "Last confirmed progress"
    : !live ? "No active worker"
    : stopping ? "Waiting for research to stop"
    : snapshot.classification === "starting" ? "Starting research" : "Research running";
  // This is the last task started, not a sequential completion frontier.
  const latest = snapshot.stage === "acquisition" ? "Saving source text"
    : activitySentence(snapshot.stage, 1);
  const activity = !connected ? `Last activity · ${latest}`
    : !live ? "Waiting for the research worker"
    : stopping ? "Work already in progress may finish"
    : snapshot.classification === "starting" ? "Waiting for the first activity"
    : snapshot.v3_waiting_for_capacity
      ? `Waiting for capacity · ${(metrics && currentActivity(metrics)) ?? latest}`
      : (metrics && currentActivity(metrics)) ?? `Latest activity · ${latest}`;
  return (
    <motion.section className="page progress-page" data-live={live} data-v3={v3} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
      <ResearchRecovery {...recovery} />
      <header className="progress-hero card">
        <div className="progress-hero-main">
          <p className="eyebrow row">
            {live ? <span className="pulse" aria-hidden="true" /> : <Icon name="clock" size={14} />}
            {v3 ? status : live ? "Research running" : "Last confirmed progress"}
            {metrics?.timeline?.finalizing ? <span>· Finalization</span>
              : activeRound != null && activeRound > 0 &&
                <span>· {`Round ${activeRound} of 6`}</span>}
            {elapsed && <span className="subtle">· {elapsed} elapsed</span>}
          </p>
          <motion.h1 layoutId={`claim-${snapshot.run_id}`}>{snapshot.raw_claim}</motion.h1>
          <p className="activity" role="status">{v3 ? activity : activitySentence(snapshot.stage, round)}</p>
        </div>
        <div className="progress-hero-side">
          {v3 ? <div className="spend">
            <span className="spend-label">Model spend <strong>{formatCost(snapshot.known_cost_subtotal_usd)}</strong></span>
            <span>{cap == null ? "Cap unavailable" : `${formatCost(cap)} model cap`}</span>
            {(!snapshot.cost_usage_complete || snapshot.known_cost_subtotal_usd == null) &&
              <small>Usage incomplete · known costs only</small>}
          </div> : <div className="spend">
            <span className="spend-label">
              <strong>{formatCost(spent)}</strong>
              {cap != null && <> of {formatCost(cap)}</>} spent
            </span>
            {cap != null && <Meter value={spent} max={cap} label={`Model spend ${formatCost(spent)} of ${formatCost(cap)} cap`} />}
            {!snapshot.cost_usage_complete && <small className="subtle">Some usage is not reported yet; the cap still holds.</small>}
          </div>}
          <CancelRun cancellation={recovery.cancellation} onCancel={recovery.onCancel} canCancel={snapshot.worker_active !== false && recovery.canCancel !== false} />
        </div>
      </header>

      {v3 && <V3EvidenceStatus evidence={metrics?.evidence_status} reviewStatus={snapshot.v3_review_status} reviewIssues={snapshot.v3_review_issues} />}
      {v3 ? <ResearchTimeline metrics={metrics} live={live && !stopping} /> : <ol className="phases" aria-label="Research phases">
        {phases.map((label, index) => (
          <li
            key={label}
            className={current !== null && index < current ? "done" : index === current ? "current" : ""}
            aria-current={index === current ? "step" : undefined}
          >
            <span className="phase-dot" aria-hidden="true">
              {current !== null && index < current ? <Icon name="check" size={12} /> : index + 1}
            </span>
            <span>{index === current && round > 1 ? `${label} · round ${round}` : label}</span>
          </li>
        ))}
      </ol>}

      {(!v3 || metrics) && <>
      <dl className="counters">
        <div><dt>Sources found</dt><dd>{metrics ? metrics.unique_works ?? "—" : found}</dd></div>
        <div><dt>{metrics ? "Sources analyzed" : "Sources read"}</dt><dd>{metrics ? metrics.analyzed_sources ?? "—" : read}</dd></div>
        <div><dt>{metrics ? "Verified findings" : "Findings so far"}</dt><dd>{(metrics ? metrics.admitted_findings : findings) ?? "—"}</dd></div>
      </dl>

      <div className="usage-row">
        {metrics ? <details className="progress-details">
          <summary>Research details</summary>
          <dl>
            {[
              ["Actions", metrics.actions], ["Searches", metrics.logical_searches],
              ["Attempts", metrics.physical_attempts], ["Source captures", metrics.captures],
              ["Capture attempts", metrics.capture_attempts], ["Unusable captures", metrics.unusable_captures],
              ["Sources with candidates", metrics.sources_with_valid_candidates], ["Withheld findings", metrics.withheld_findings],
              ["Pending evidence groups", metrics.pending_groups], ["References screened", metrics.screened_references],
              ["Quotes", metrics.quotes], ["Confirmed studies", metrics.confirmed_studies],
              ["Unresolved calls", metrics.budget.unresolved.length], ["Calls without usage data", metrics.budget.unmeasured.length],
            ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? "Unavailable"}</dd></div>)}
          </dl>
          {metrics.stop && <p>{metrics.stop.reason === "strategy" ? "Director concluded research" : `${readableStage(metrics.stop.reason)} · ${metrics.stop.detail}`}</p>}
          <Balances budget={metrics.budget} />
          <ModelUsageDisclosure snapshot={snapshot} />
        </details> : <ModelUsageDisclosure snapshot={snapshot} />}
      </div>

      {metrics ? <RankedSources runId={snapshot.run_id} database={snapshot.db_path} watching={live} paused={!connected} /> : <LiveSourceShortlist
        key={JSON.stringify([snapshot.db_path, snapshot.run_id])}
        runId={snapshot.run_id}
        database={snapshot.db_path}
        watching={live}
      />}
      </>}
    </motion.section>
  );
}

type Budget = NonNullable<RunSnapshot["v3_metrics"]>["budget"];

function Balances({ budget }: { budget: Budget }) {
  return (["model", "provider", "acquisition"] as const).map((group) => {
    const rows = budget.balances.filter((row) => row.resource.startsWith(group + "/"));
    if (!rows.length) return null;
    return (
      <section key={group}>
        <h3>{group === "model" ? "Model usage" : group === "provider" ? "Search and citation providers" : "Source capture providers"}</h3>
        {rows.map((row) => {
          const [, ...parts] = row.resource.split("/");
          const unit = parts.pop();
          const name = parts.map(readableStage).join(" ");
          return (
            <div key={row.resource}>
              <strong>{name} {unit === "usd" ? "Cost (USD)" : readableStage(unit ?? "")}</strong>
              <dl>
                <div><dt>Limit</dt><dd>{row.limit}</dd></div>
                <div><dt>Known usage</dt><dd>{row.spent}</dd></div>
                <div><dt>Projected</dt><dd>{row.forecast}</dd></div>
                <div><dt>Held</dt><dd>{row.held}</dd></div>
                <div><dt>Committed</dt><dd>{row.committed}</dd></div>
                <div><dt>Remaining</dt><dd>{row.remaining}</dd></div>
              </dl>
            </div>
          );
        })}
      </section>
    );
  });
}
