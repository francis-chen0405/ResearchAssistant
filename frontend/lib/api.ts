import { settingsCatalog } from "./generated/api-contracts";
import type { ApiSchemas, ApiResponses } from "./generated/api-contracts";

// FastAPI emits defaulted fields in these current response envelopes. Nested
// historical optional fields stay optional in the generated schema.
export type ServiceDiagnostic = ApiSchemas["ServiceDiagnostic"];
export type Configuration = Required<
  ApiResponses["POST /api/configuration/check"]
> & {stage_checks?: ApiSchemas["StagePreflight"][]};
export type ResearchProgress = ApiSchemas["ResearchProgress"];
export type V2ProviderRunDiagnostics = ApiSchemas["V2ProviderRunDiagnostics"];
export type V2RunDiagnostics = ApiSchemas["V2RunDiagnostics"] &
  Required<
    Pick<
      ApiSchemas["V2RunDiagnostics"],
      | "configured_providers"
      | "provider_outcomes"
      | "search_attempts"
      | "search_results"
      | "acquisition_attempts"
      | "sources_acquired"
      | "sources_survived_probe"
      | "sources_queued_for_analysis"
      | "sources_analyzed"
      | "approved_evidence_records"
    >
  >;
export type RunSnapshot = Omit<
  Required<ApiResponses["GET /api/research/{run_id}"]>,
  "research_controls" | "v2_diagnostics" | "v3_metrics" | "v3_resume_settings" | "v3_waiting_for_capacity" | "v3_review_status" | "v3_review_issues"
> & {
  research_controls: ApiSchemas["ResearchControls"] &
    Required<
      Pick<
        ApiSchemas["ResearchControls"],
        "research_mode" | "sources_per_stance_per_round" | "discovery_providers"
      >
    >;
  v2_diagnostics: V2RunDiagnostics | null;
  v3_metrics?: ApiSchemas["V3Metrics"] | null;
  v3_review_status?: ApiSchemas["LiveRunSnapshot"]["v3_review_status"];
  v3_review_issues?: string[];
  v3_waiting_for_capacity?: boolean | null;
  v3_resume_settings?: ApiSchemas["V3ResumeSettings"] | null;
};
export type UsageTokenCount = ApiSchemas["LiveTokenCount"];
export type ModelUsageCostBasis = ApiSchemas["ModelUsageCostBasis"];
export type HistoryItem = ApiSchemas["LiveHistoryItem"];
export type RecordCompatibilityResult = ApiSchemas["RecordCompatibilityResult"];
export type SourcePreview = ApiSchemas["V2PreviewResult"];
export type ResearchTrail = ApiResponses["GET /api/research/{run_id}/trail"];
export type ResearchTrailItem = ApiSchemas["ResearchTrailItem"];
export type SourceLeadsResponse = Required<
  ApiResponses["GET /api/research/{run_id}/source-leads"]
>;
export type SourceLead = SourceLeadsResponse["items"][number];
export type LiveSourcesResponse = Required<
  ApiSchemas["LiveSourcesPage"]
>;
export type LiveSource = LiveSourcesResponse["items"][number];
export type V2ResultSource = ApiSchemas["V2ResultSource"];
export type V2FinalResearchOutput =
  ApiResponses["GET /api/research/{run_id}/v2-result"];
export type V2EvidenceDisplay = Required<
  ApiResponses["GET /api/research/{run_id}/v2-evidence"]
>;
export type StartInput = ApiSchemas["ResearchStartInput"];
export type ProviderSelection = Required<
  Pick<
    StartInput,
    "use_serpsearch" | "use_exa" | "use_openalex" | "use_arxiv" | "use_pubmed" | "use_brave" | "use_serper" | "use_serper_scholar"
  >
>;

// Build resumes directly from the saved execution settings. Budget balances
// retain decimal spelling used in the journal's strict execution identity.
export function buildV3ResumeInput(snapshot: RunSnapshot): StartInput {
  const resume = snapshot.v3_resume_settings;
  if (!resume) throw new Error("This run has no resumable V3 settings.");
  const controls = resume.controls;
  const providers = new Set(controls.discovery_providers ?? []);
  const balances = snapshot.v3_metrics?.budget.balances;
  const limit = (resource: string, fallback: string) =>
    String(balances?.find((balance) => balance.resource === resource)?.limit ?? fallback);
  return {
    model_profile: "configurable-2026-09",
    stage_models: resume.stage_models as StartInput["stage_models"],
    raw_claim: snapshot.raw_claim,
    db_path: snapshot.db_path,
    run_id: snapshot.run_id,
    max_tokens: resume.max_tokens,
    max_llm_calls: resume.max_llm_calls,
    max_cost_usd: limit("model/usd", resume.max_cost_usd),
    support_enabled: resume.directions.support_enabled,
    challenge_enabled: resume.directions.challenge_enabled,
    sources_per_stance_per_round: controls.sources_per_stance_per_round as StartInput["sources_per_stance_per_round"],
    provider_request_limits: controls.provider_request_limits ?? {},
    metadata_depth: controls.metadata_depth as StartInput["metadata_depth"],
    seed_expansion_enabled: controls.seed_expansion_enabled ?? undefined,
    scholarly_search_mode: controls.scholarly_search_mode ?? undefined,
    use_serpsearch: providers.has("serpsearch"),
    use_exa: providers.has("exa"),
    use_openalex: providers.has("openalex"),
    use_arxiv: providers.has("arxiv"),
    use_pubmed: providers.has("pubmed"),
    use_brave: providers.has("brave"),
    use_serper: providers.has("serper"),
    use_serper_scholar: providers.has("serper_scholar"),
    use_crossref: false,
    semantic_retrieval: resume.semantic_retrieval,
    citation_providers: resume.citation_providers,
    firecrawl_max_cost_usd: limit("acquisition/firecrawl/usd", resume.firecrawl_max_cost_usd ?? "0"),
  };
}

const API_URL =
  process.env.NEXT_PUBLIC_RESEARCH_API_URL ?? "http://127.0.0.1:8765";

export const EXPECTED_API_VERSION = "v3-reliability-2";

export const STAGE_MODEL_KEYS = [
  "planner",
  "scout",
  "gap_analysis",
  "search_agent",
  "source_selection",
  "extractor",
  "analyst",
] as const;

export type StageModelKey = (typeof STAGE_MODEL_KEYS)[number];
export type ModelChoiceId = ApiSchemas["ModelAlias"];
export type StageModels = Record<StageModelKey, ModelChoiceId>;
export type CitationProvider = ApiSchemas["CitationProvider"];
type V3Stages = Required<ApiSchemas["V3SavedStageModels"]>;
export function readStages(stages: V3Stages): StageModels {
  const {research_director, ...rest} = stages;
  return {...rest, gap_analysis: research_director};
}
function writeStages(stages: StageModels): V3Stages {
  const {gap_analysis, ...rest} = stages;
  return {...rest, research_director: gap_analysis};
}

export const DEFAULT_STAGE_MODELS: StageModels = {
  planner: "gpt-6-luna-xhigh",
  scout: "gpt-6-luna-high",
  gap_analysis: "gpt-6-luna-xhigh",
  search_agent: "gpt-6-luna-xhigh",
  source_selection: "gpt-6-luna-xhigh",
  extractor: "gpt-6-luna-high",
  analyst: "gpt-6-luna-xhigh",
};

export type ModelOption = Omit<ApiSchemas["ModelOptionDisplay"], "id"> &
  Partial<ApiSchemas["V3ModelOption"]> & {id: ModelChoiceId};
export type ModelOptions = Partial<Omit<ApiSchemas["V3ModelOptionsResponse"], "choices" | "defaults">> &
  { choices: ModelOption[]; defaults: StageModels };

function catalogForRenderer(raw: ApiSchemas["V3ModelOptionsResponse"]): ModelOptions {
  return {...raw, defaults: readStages(raw.defaults as V3Stages)};
}
export const fallbackCatalog = catalogForRenderer(settingsCatalog);

type SavedSettings = Omit<InterfaceSettings, "stageModels"> & {stageModels: V3Stages};
function readSettings(raw: InterfaceSettings | SavedSettings): InterfaceSettings {
  if (!("settingsVersion" in raw)) return raw as InterfaceSettings;
  if (raw.settingsVersion !== "research-settings-1" || !Number.isSafeInteger(raw.revision)
      || typeof raw.semanticRetrieval !== "boolean" || !Array.isArray(raw.citationProviders)
      || !("research_director" in raw.stageModels)) throw new Error("Invalid preferences");
  const stageModels = readStages(raw.stageModels);
  for (const stage of STAGE_MODEL_KEYS) {
    const id = stageModels[stage];
    if (!fallbackCatalog.choices.some(choice => choice.id === id)
        && !Object.hasOwn(fallbackCatalog.retired_efforts ?? {}, id))
      throw new Error("Unrecognized saved model selection. Reload Settings.");
  }
  return {...raw, stageModels};
}

type StartResult = ApiResponses["POST /api/research/start"];
type CredentialInput = Omit<
  ApiSchemas["CredentialSetupRequest"],
  "model_profile" | "stage_models"
>;

function readableErrorDetail(detail: unknown): string | null {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const message = (detail as { message?: unknown }).message;
    return typeof message === "string" && message.trim() ? message : null;
  }
  if (!Array.isArray(detail)) return null;
  const messages = detail.flatMap((item): string[] => {
    if (!item || typeof item !== "object") return [];
    const message = (item as { msg?: unknown }).msg;
    return typeof message === "string" && message.trim() ? [message] : [];
  });
  return messages.length ? messages.join(" ") : null;
}

async function request<T>(
  path: string,
  init?: RequestInit,
  timeoutMs?: number,
): Promise<T> {
  // Bound the whole read, including its response body, and release both timers
  // and lifecycle listeners on every exit. Mutations opt in explicitly.
  const controller = new AbortController();
  const timer = timeoutMs === undefined || init?.signal?.aborted
    ? undefined
    : window.setTimeout(
        () => controller.abort(new Error("The local service took too long to respond.")),
        timeoutMs,
      );
  const abort = () => {
    controller.abort(init?.signal?.reason);
    if (timer !== undefined) window.clearTimeout(timer);
  };
  if (init?.signal?.aborted) abort();
  else init?.signal?.addEventListener("abort", abort, { once: true });
  try {
    controller.signal.throwIfAborted();
    const response = await fetch(`${API_URL}${path}`, {
      ...init,
      signal: controller.signal,
      headers: { "Content-Type": "application/json", ...init?.headers },
      cache: "no-store",
    });
    if (!response.ok) {
      const payload = (await response.json().catch(() => null)) as {
        detail?: unknown;
      } | null;
      const detail =
        readableErrorDetail(payload?.detail) ??
        "The local service could not complete that request.";
      throw new Error(detail);
    }
    const payload = (await response.json()) as T;
    controller.signal.throwIfAborted();
    return payload;
  } finally {
    if (timer !== undefined) window.clearTimeout(timer);
    init?.signal?.removeEventListener("abort", abort);
  }
}

async function startService(): Promise<ServiceDiagnostic> {
  const deadline = Date.now() + 30_000;
  const timedRequest = (path: string, init?: RequestInit) =>
    request<ServiceDiagnostic>(path, {
      ...init,
      signal: AbortSignal.timeout(Math.max(1, deadline - Date.now())),
    });
  let service = await timedRequest("/api/service/start", { method: "POST" });
  while (!service.wigolo_ready && service.state === "starting") {
    if (Date.now() >= deadline)
      throw new Error(
        "Research tools did not start in time. Open Settings to retry.",
      );
    await new Promise<void>((resolve) =>
      setTimeout(resolve, Math.min(500, deadline - Date.now())),
    );
    if (Date.now() >= deadline)
      throw new Error(
        "Research tools did not start in time. Open Settings to retry.",
      );
    service = await timedRequest("/api/service");
  }
  return service;
}

let preferencesSaveQueue: Promise<unknown> = Promise.resolve();

function savePreferences(
  settings: InterfaceSettings,
): Promise<InterfaceSettings> {
  const body = JSON.stringify(settings.settingsVersion
    ? {...settings, stageModels: writeStages(settings.stageModels)} : settings);
  const operation = preferencesSaveQueue.then(() =>
    request<InterfaceSettings | SavedSettings>("/api/preferences", {
      method: "POST",
      body,
    }).then(readSettings),
  );
  preferencesSaveQueue = operation.catch(() => undefined);
  return operation;
}

export const researchApi = {
  health: (signal?: AbortSignal) => request<ApiSchemas["ApiHealth"]>("/api/health", { signal }, 5000),
  profiles: () => request<ModelProfile[]>("/api/model-profiles"),
  modelOptions: async (): Promise<ModelOptions> => {
    const raw = await request<ApiSchemas["V3ModelOptionsResponse"] | ApiResponses["GET /api/model-options"]>("/api/model-options");
    return "catalog_version" in raw ? catalogForRenderer(raw) : raw as ModelOptions;
  },
  checkConnection: (name: string, stageModels: StageModels) =>
    request<ApiResponses["POST /api/credentials/{name}/check"]>(
      `/api/credentials/${encodeURIComponent(name)}/check`,
      {
        method: "POST",
        body: JSON.stringify({
          model_profile: "configurable-2026-09",
          stage_models: stageModels,
        }),
      },
    ),
  importHistory: (source: string, signal?: AbortSignal) =>
    request<ApiResponses["POST /api/history/import"]>(
      `/api/history/import?source=${encodeURIComponent(source)}`,
      { method: "POST", signal },
    ),
  preferences: (signal?: AbortSignal) =>
    request<InterfaceSettings | SavedSettings>("/api/preferences", { signal }).then(readSettings),
  savePreferences,
  removeCredential: (name: string) =>
    request<ApiResponses["POST /api/credentials/{name}/remove"]>(
      `/api/credentials/${encodeURIComponent(name)}/remove`,
      { method: "POST" },
    ),
  configuration: (
    stageModels: StageModels,
    selection: ProviderSelection,
    signal?: AbortSignal,
    limits?: Pick<InterfaceSettings, "maxTokens" | "maxCost" | "maxCalls">,
  ) =>
    request<Configuration>("/api/configuration/check", {
      method: "POST",
      signal,
      body: JSON.stringify({
        model_profile: "configurable-2026-09",
        stage_models: limits ? writeStages(stageModels) : stageModels,
        ...(limits && {max_tokens: limits.maxTokens, max_cost_usd: limits.maxCost, max_llm_calls: limits.maxCalls}),
        use_serpsearch: selection.use_serpsearch,
        use_exa: selection.use_exa,
        use_openalex: selection.use_openalex,
        use_arxiv: selection.use_arxiv,
        use_pubmed: selection.use_pubmed,
        use_brave: selection.use_brave,
        use_serper: selection.use_serper,
        use_serper_scholar: selection.use_serper_scholar,
      }),
    }),
  saveCredentials: (
    payload: CredentialInput,
    stageModels: StageModels,
    selection: ProviderSelection,
  ) =>
    request<ApiResponses["POST /api/credentials"]>(
      `/api/credentials?${new URLSearchParams({
        use_serpsearch: String(selection.use_serpsearch),
        use_exa: String(selection.use_exa),
        use_openalex: String(selection.use_openalex),
        use_arxiv: String(selection.use_arxiv),
        use_pubmed: String(selection.use_pubmed),
        use_brave: String(selection.use_brave),
        use_serper: String(selection.use_serper),
        use_serper_scholar: String(selection.use_serper_scholar),
      }).toString()}`,
      {
        method: "POST",
        body: JSON.stringify({
          model_profile: "configurable-2026-09",
          stage_models: stageModels,
          ...payload,
        }),
      },
    ),
  resumeV3: (snapshot: RunSnapshot) =>
    request<StartResult>("/api/research/start", {
      method: "POST",
      body: JSON.stringify(buildV3ResumeInput(snapshot)),
    }),
  start: (
    payload: Omit<StartInput, "stage_models"> & {stage_models: StageModels},
    v3?: { semanticRetrieval: boolean; citationProviders: CitationProvider[]; firecrawlMaxCostUsd: string },
  ) =>
    request<StartResult>("/api/research/start", {
      method: "POST",
      body: JSON.stringify(v3 ? {
        ...payload,
        stage_models: writeStages(payload.stage_models),
        semantic_retrieval: v3.semanticRetrieval,
        citation_providers: v3.citationProviders,
        firecrawl_max_cost_usd: v3.firecrawlMaxCostUsd,
      } : payload),
    }),
  snapshot: (runId: string, database: string, signal?: AbortSignal) =>
    request<RunSnapshot>(
      `/api/research/${runId}?db_path=${encodeURIComponent(database)}`,
      { signal },
      10_000,
    ),
  cancel: (runId: string, database: string, signal?: AbortSignal) =>
    request<ApiResponses["POST /api/research/{run_id}/cancel"]>(
      `/api/research/${runId}/cancel`,
      {
        method: "POST",
        signal,
        body: JSON.stringify({ db_path: database }),
      },
      10_000,
    ),
  history: (database: string) =>
    request<ApiResponses["GET /api/history"]>(
      `/api/history?db_path=${encodeURIComponent(database)}`,
    ),
  trail: (runId: string, database: string, signal?: AbortSignal) =>
    request<ApiResponses["GET /api/research/{run_id}/trail"]>(
      `/api/research/${runId}/trail?db_path=${encodeURIComponent(database)}`,
      { signal },
    ),
  sourceLeads: (
    runId: string,
    database: string,
    offset = 0,
    limit = 50,
    signal?: AbortSignal,
  ) =>
    request<SourceLeadsResponse>(
      `/api/research/${runId}/source-leads?${new URLSearchParams({
        db_path: database,
        offset: String(offset),
        limit: String(limit),
      }).toString()}`,
      { signal },
    ),
  rankedSources: (runId: string, database: string, options: {
    scope: "live" | "trail" | "all"; cursor?: string; known?: string; signal: AbortSignal;
  }) => {
    const query = new URLSearchParams({ db_path: database, scope: options.scope });
    if (options.known) query.set("known", options.known);
    if (options.cursor) query.set("cursor", options.cursor);
    return request<ApiSchemas["V3Page"]>(`/api/research/${runId}/live-sources?${query}`, {signal: options.signal}, 10000);
  },
  liveSources: (
    runId: string,
    database: string,
    options: { known?: string; offset?: number; signal: AbortSignal },
  ) => {
    const query = new URLSearchParams({ db_path: database });
    if (options.known !== undefined) query.set("known", options.known);
    if (options.offset !== undefined) query.set("offset", String(options.offset));
    return request<LiveSourcesResponse>(
      `/api/research/${runId}/live-sources?${query}`,
      { signal: options.signal },
      10_000,
    );
  },
  v2Result: (runId: string, database: string, signal?: AbortSignal) =>
    request<V2FinalResearchOutput>(
      `/api/research/${runId}/v2-result?db_path=${encodeURIComponent(database)}`,
      { signal },
    ),
  v2Evidence: (runId: string, database: string, signal?: AbortSignal) =>
    request<V2EvidenceDisplay>(
      `/api/research/${runId}/v2-evidence?db_path=${encodeURIComponent(database)}`,
      { signal },
    ),
  /** Read-only: the server re-verifies the release, then renders a fresh file. */
  exportBrief: async (
    runId: string,
    database: string,
    format: "pdf" | "docx" | "markdown",
    releaseHash?: string | null,
  ): Promise<Blob> => {
    const query = new URLSearchParams({ db_path: database, format });
    if (releaseHash) query.set("release_sha256", releaseHash);
    const response = await fetch(
      `${API_URL}/api/research/${runId}/export?${query}`,
      { cache: "no-store", signal: AbortSignal.timeout(60_000) },
    );
    if (!response.ok) {
      const payload = (await response.json().catch(() => null)) as { detail?: unknown } | null;
      throw new Error(readableErrorDetail(payload?.detail) ?? "The export could not be created.");
    }
    return response.blob();
  },
  service: () => request<ServiceDiagnostic>("/api/service"),
  startService,
  stopService: () =>
    request<ServiceDiagnostic>("/api/service/stop", { method: "POST" }),
};

export type InterfaceSettings = Omit<
  Required<ApiSchemas["InterfaceSettings"]>,
  "modelProfile" | "stageModels"
> & Pick<ApiSchemas["V3InterfaceSettings"], "settingsVersion" | "semanticRetrieval" | "citationProviders" | "revision" | "firecrawlMaxCostUsd"> & {
  modelProfile: "configurable-2026-09";
  stageModels: StageModels;
};
export type ModelProfile = Omit<ApiSchemas["ModelProfile"], "models"> & {
  models: Required<ApiSchemas["SupportedModel"]>[];
};
