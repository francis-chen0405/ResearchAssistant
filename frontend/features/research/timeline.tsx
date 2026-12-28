import { Icon } from "@/components/icons";
import type { RunSnapshot } from "@/lib/api";

type Metrics = NonNullable<RunSnapshot["v3_metrics"]>;
type Round = NonNullable<Metrics["timeline"]>["rounds"][number];
type Stage = Round["activities"][number]["stage"];

const groups: { label: string; stages: Stage[] }[] = [
  { label: "Planning research", stages: ["planner", "search_agent"] },
  { label: "Searching for sources", stages: ["page", "citation"] },
  { label: "Scouting results", stages: ["scout"] },
  { label: "Selecting sources", stages: ["source_selection"] },
  { label: "Reading sources", stages: ["capture", "resolve"] },
  { label: "Extracting evidence", stages: ["extractor"] },
  { label: "Analyzing evidence", stages: ["analyst"] },
  { label: "Research Director", stages: ["research_director"] },
  { label: "Finalizing results", stages: [] },
];

const decisions = {
  targeted: "Requested a targeted search",
  broad: "Requested a broader search",
  continue: "Continue current research",
  stop: "Conclude after pending work",
};

export function currentActivity(metrics: Metrics) {
  const timeline = metrics.timeline;
  if (!timeline) return null;
  if (timeline.released) return "Results ready";
  if (timeline.finalizing) return "Finalizing results";
  const active = timeline.rounds.flatMap(r => r.activities.filter(a => a.active));
  const names = groups.flatMap(({ stages, label }) => {
    if (!active.some(a => stages.includes(a.stage))) return [];
    if (stages.includes("citation") && active.some(a => a.stage === "citation"))
      return [active.some(a => a.stage === "page") ? "Searching sources and citations" : "Following citations"];
    if (stages.includes("search_agent") && active.some(a => a.stage === "search_agent"))
      return ["Planning follow-up searches"];
    return [label === "Research Director" ? "Reviewing open questions" : label];
  });
  return names.join(" · ") || (metrics.stop ? "Closing research" : "Preparing the next activity");
}

export function ResearchTimeline({ metrics, live = false }: { metrics?: Metrics | null; live?: boolean }) {
  const timeline = metrics?.timeline;
  const rounds = timeline?.rounds ?? [];
  const latest = rounds.at(-1);
  const stop = metrics?.stop;
  const resource = stop?.reason === "budget" ? stop.detail.match(/blocked by ([\w/-]+)$/)?.[1] : undefined;
  const resourceLabel = resource ? (new Map([
    ["model/tokens", "model tokens"], ["model/calls", "model calls"], ["model/usd", "model spending"],
  ]).get(resource) ?? resource.replaceAll("/", " ")) : undefined;

  function activities(round: Round | undefined, history: boolean) {
    return <ol className="phases timeline-grid" aria-label="Research activities">
      {groups.map(({ label, stages }, index) => {
        const final = !stages.length;
        if (final && history) return null;
        const work = round?.activities.filter(a => stages.includes(a.stage)) ?? [];
        const count = work.reduce((sum, a) => sum + a.completed, 0);
        const pending = work.reduce((sum, a) => sum + a.active, 0);
        const unknown = work.some(a => a.unknown);
        const failures = work.reduce((sum, a) => sum + a.failed, 0);
        const running = live && (final ? timeline?.finalizing : pending > 0);
        const done = final ? timeline?.released : !pending && count > 0 && !failures && !unknown;
        const note = running ? pending > 1 ? `${pending} active` : "Active"
          : pending || unknown ? "Unconfirmed"
          : failures ? `${count} done · ${failures} failed`
          : count > 1 ? `${count} done`
          : done ? "Done" : round?.settled && !final && (history || !stages.includes("research_director") || stop) ? "Skipped" : "";
        return <li key={label} className={running ? "current" : done ? "done" : ""}>
          <span className="phase-dot" aria-hidden="true">{done ? <Icon name="check" size={12} /> : index + 1}</span>
          <span>{label}</span>
          <small>{note}</small>
        </li>;
      })}
    </ol>;
  }

  function context(round?: Round) {
    const facts = [
      round?.decision && `Director · ${decisions[round.decision]}`,
      round?.semantic && "Semantic retrieval used",
      round?.activities.some(a => a.stage === "citation" && a.completed) && "Citations searched",
      round?.access_denied && `${round.access_denied} inaccessible`,
    ].filter(Boolean);
    return facts.length ? <p>{facts.join(" · ")}</p> : null;
  }

  return <section className="research-timeline" aria-label="Research timeline">
    {!latest && !metrics?.rounds && <p>Up to 6 rounds</p>}
    {rounds.slice(0, -1).map(round =>
      <details key={round.number}>
        <summary>Round {round.number} · {round.settled ? "Settled" : live && round.activities.some(a => a.active) ? "Active" : "Unsettled"}
          {round.decision && ` · ${decisions[round.decision]}`}</summary>
        {activities(round, true)}
        {context(round)}
      </details>
    )}
    {activities(latest, false)}
    {context(latest)}
    {metrics && metrics.quotes > 0 && <p>{metrics.quotes} verified {metrics.quotes === 1 ? "quotation" : "quotations"}</p>}
    {stop?.reason === "budget" && <p className="timeline-limit">Budget limit{resourceLabel ? ` · ${resourceLabel}` : ""}
      {timeline?.review_token_shortfall && ` · ${timeline.review_token_shortfall.toLocaleString()} tokens short at Director briefing`}</p>}
  </section>;
}
