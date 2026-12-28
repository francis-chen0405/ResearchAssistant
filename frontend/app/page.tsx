"use client";

import { AnimatePresence, MotionConfig, useReducedMotion } from "motion/react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Header, Notice, PreferencesStatus, ResearchPage } from "@/features/shell/views";
import { HomeView } from "@/features/shell/home";
import { ResearchView, StartingView } from "@/features/research/composer";
import { ProgressView } from "@/features/research/progress";
import { ResultView } from "@/features/results/result";
import { HistoryView } from "@/features/history/history";
import { AdvancedPanel, type SettingsSection } from "@/features/preferences/panel";
import { usePreferences } from "@/features/preferences/use-preferences";
import { useConfiguration } from "@/features/preferences/use-configuration";
import { useResearch } from "@/features/research/use-research";
import { useHistory } from "@/features/history/use-history";
import { terminalStates } from "@/features/shared/presentation";
import type { MainView, Settings } from "@/features/preferences/settings";
import type { RetryKind } from "@/features/results/result";
import { readStages } from "@/lib/api";

type ToastTone = "info" | "success" | "warning" | "error";
const inferTone = (message: string): ToastTone =>
  /could not|couldn.t|failed|not available|unavailable|error|not ready|refus/i.test(message)
    ? "error"
    : /saved|removed|restored|copied|started/i.test(message)
      ? "success"
      : "info";

export default function Home() {
  const systemReducedMotion = useReducedMotion();
  const [lessMotion, setLessMotion] = useState(false);
  const reduceMotion = lessMotion || systemReducedMotion;
  const [view, setView] = useState<MainView>("home");
  const [settingsOpen, setSettingsOpen] = useState<SettingsSection | "auto" | null>(null);
  const [toast, setToast] = useState<{ message: string; tone: ToastTone } | null>(null);
  const setNotice = useCallback(
    (message: string | null) => setToast(message ? { message, tone: inferTone(message) } : null),
    [],
  );
  const notify = useCallback(
    (message: string, tone: ToastTone = "info") => setToast({ message, tone }),
    [],
  );
  const [offline, setOffline] = useState(false);
  const { settings, setSettings, modelOptions, preferencesStatus, retryPreferences } =
    usePreferences(setNotice);
  const preferencesReady = preferencesStatus === "ready";
  const { configuration, backendMismatch, refreshConfiguration, updateService, changeService } =
    useConfiguration(settings, setSettings, setOffline, setNotice);
  const research = useResearch(setNotice, setOffline, view === "research" && preferencesReady);
  const history = useHistory(
    settings.dbPath,
    view,
    research,
    setView,
    setNotice,
    setOffline,
  );
  const { snapshot, activeRun } = research;

  const updateSettings = (next: Settings) => {
    if (next.dbPath !== settings.dbPath) {
      history.invalidateDatabase();
      research.clearTerminalOutsideDatabase(next.dbPath);
    }
    setSettings(next);
  };
  const selectImportedDatabase = (database: string) => {
    history.invalidateDatabase();
    research.clearTerminalOutsideDatabase(database);
    setSettings((current) => ({ ...current, dbPath: database, runId: "" }));
  };
  const newResearch = () => {
    history.invalidateSelection();
    research.reset();
    setNotice(null);
    setView("research");
  };
  const goNew = () => (runActive || research.busy ? navigate("research") : newResearch());
  const retryRun = (kind: RetryKind) => {
    if (!snapshot) return;
    const resume = snapshot.v3_resume_settings;
    if (kind === "resume" && snapshot.v3_metrics && !resume) {
      notify("This saved run cannot be resumed with the available settings.", "warning");
      return;
    }
    const controls = resume?.controls ?? snapshot.research_controls;
    const providers = controls.discovery_providers ?? [];
    const uses = (name: string) => providers.includes(name as never);
    const frozen: Settings = {
      ...settings,
      runId: kind === "resume" ? snapshot.run_id : "",
      dbPath: snapshot.db_path,
      supportEnabled: resume?.directions.support_enabled ?? (snapshot.supporting.status !== "disabled"),
      challengeEnabled: resume?.directions.challenge_enabled ?? (snapshot.opposing.status !== "disabled"),
      sourceTarget: (controls.sources_per_stance_per_round ?? settings.sourceTarget) as Settings["sourceTarget"],
      maxCost: snapshot.cost_budget_limit_usd != null ? String(snapshot.cost_budget_limit_usd) : settings.maxCost,
      ...(resume ? {
        settingsVersion: "research-settings-1" as const,
        stageModels: readStages(resume.stage_models as Required<typeof resume.stage_models>),
        maxCost: String(resume.max_cost_usd),
        maxTokens: resume.max_tokens,
        maxCalls: resume.max_llm_calls,
        providerRequestLimits: controls.provider_request_limits ?? {},
        metadataDepth: controls.metadata_depth ?? settings.metadataDepth,
        seedExpansionEnabled: controls.seed_expansion_enabled ?? false,
        scholarlySearchMode: controls.scholarly_search_mode ?? settings.scholarlySearchMode,
        semanticRetrieval: resume.semantic_retrieval,
        firecrawlMaxCostUsd: String(resume.firecrawl_max_cost_usd ?? "0"),
        citationProviders: resume.citation_providers,
        useCrossref: false,
      } : {}),
      ...(providers.length
        ? {
            useSerpSearch: uses("serpsearch"),
            useExa: uses("exa"),
            useOpenAlex: uses("openalex"),
            useArxiv: uses("arxiv"),
            usePubmed: uses("pubmed"),
            useBrave: uses("brave"),
            useSerper: uses("serper"),
            useSerperScholar: uses("serper_scholar"),
          }
        : {}),
    };
    history.invalidateSelection();
    research.setClaim(snapshot.raw_claim);
    void research.beginResearch(null, frozen, configuration, updateService, snapshot.raw_claim,
      Boolean(resume && kind === "resume"), kind === "resume" && resume ? snapshot : undefined);
  };
  const navigate = (next: MainView) => {
    if (next !== "history") history.invalidateSelection();
    setView(next);
    setNotice(null);
  };
  const providerState = offline
    ? "offline"
    : configuration?.configured
      ? "ready"
      : configuration?.saved_credentials.length
        ? "saved"
        : "setup";
  const runActive = Boolean(
    activeRun && (!snapshot || !terminalStates.has(snapshot.classification)) && snapshot?.worker_active !== false,
  );
  // Tell the user when a run they are watching finishes. Polling runs on the
  // research view; the header indicator keeps the run reachable from elsewhere.
  const watched = useRef<{ runId: string; terminal: boolean } | null>(null);
  useEffect(() => {
    if (!snapshot) return;
    const terminal = terminalStates.has(snapshot.classification);
    const previous = watched.current;
    watched.current = { runId: snapshot.run_id, terminal };
    if (previous?.runId !== snapshot.run_id || previous.terminal || !terminal) return;
    const timer = window.setTimeout(() => {
      if (snapshot.classification === "released") notify("Research complete. The result is ready.", "success");
      else notify("Research stopped before completing. The page explains what was saved.", "warning");
    }, 0);
    return () => window.clearTimeout(timer);
  }, [snapshot, notify]);
  const recovery = {
    connection: research.connection,
    lastConfirmedAt: research.lastConfirmedAt,
    cancellation: research.cancellation,
    onReconnect: research.reconnect,
    onHistory: () => navigate("history"),
    onCancel: research.cancel,
    canCancel: snapshot?.worker_active !== false,
  };

  return (
    <MotionConfig
      reducedMotion={lessMotion ? "always" : "user"}
      transition={{ duration: 0.42, ease: [0.22, 1, 0.36, 1] }}
    >
      <main className="site-shell" data-reduced={Boolean(reduceMotion)}>
        <Header
          view={view === "research" && activeRun ? null : view}
          onHome={() => navigate("home")}
          setupNeeded={providerState !== "ready"}
          preferencesReady={preferencesReady}
          onNew={goNew}
          onHistory={() => navigate("history")}
          onSettings={() => setSettingsOpen("auto")}
          runActive={runActive}
          onRun={() => navigate("research")}
        />
        {backendMismatch && <p role="alert" className="notice">
          An older ResearchAssistant backend is running. Stop the backend with Ctrl+C in its Terminal tab,
          then start it again from the project folder.
        </p>}
        <AnimatePresence mode="wait">
          {preferencesStatus !== "ready" ? (
            <PreferencesStatus
              key="preferences"
              status={preferencesStatus}
              onRetry={() => void retryPreferences()}
            />
          ) : view === "history" ? (
            <HistoryView
              key="history"
              items={history.history}
              loading={history.loading}
              onOpen={history.openHistoryRun}
              onNew={newResearch}
            />
          ) : view === "home" ? (
            <HomeView key="home" onResearch={goNew} />
          ) : !snapshot && !activeRun ? (
            <ResearchPage
              key="compose"
              composer={
                <ResearchView
                  settings={settings}
                  onSettings={updateSettings}
                  ready={Boolean(configuration?.configured && !offline)}
                  blockedReason={configuration?.stage_checks?.find(check => check.status === "blocked" && check.resource !== "credential")?.message}
                  onReviewModels={() => setSettingsOpen("models")}
                  onSetup={() => setSettingsOpen("providers")}
                  claim={research.claim}
                  busy={research.busy}
                  onClaim={research.setClaim}
                  onSubmit={(event) => void research.beginResearch(event, settings, configuration, updateService)}
                />
              }
            />
          ) : snapshot && !(activeRun && snapshot.classification === "starting" && snapshot.stage === "startup" && !snapshot.v3_metrics) ? (
            terminalStates.has(snapshot.classification) ? (
              <ResultView
                key={`result-${snapshot.db_path}-${snapshot.run_id}-${snapshot.classification}`}
                snapshot={snapshot}
                onNew={newResearch}
                onRetry={retryRun}
                notify={notify}
              />
            ) : (
              <ProgressView
                key={`progress-${snapshot.db_path}-${snapshot.run_id}`}
                snapshot={snapshot}
                startedAt={research.startedAt}
                {...recovery}
              />
            )
          ) : activeRun ? (
            <StartingView
              key="starting"
              claim={research.claim}
              reduceMotion={Boolean(reduceMotion)}
              {...recovery}
            />
          ) : null}
        </AnimatePresence>
        <AnimatePresence>
          {toast && (
            <Notice message={toast.message} tone={toast.tone} onClose={() => setToast(null)} />
          )}
          {preferencesReady && settingsOpen && (
            <AdvancedPanel
              key="settings"
              settings={settings}
              configuration={configuration}
              modelOptions={modelOptions}
              lessMotion={lessMotion}
              onLessMotion={setLessMotion}
              initialSection={settingsOpen === "auto" ? undefined : settingsOpen}
              active={Boolean(
                research.busy ||
                  (activeRun &&
                    (!snapshot || !terminalStates.has(snapshot.classification))),
              )}
              onSettings={updateSettings}
              onImportedDatabase={selectImportedDatabase}
              onClose={() => setSettingsOpen(null)}
              onService={changeService}
              onProvidersSaved={async (message) => {
                setNotice(message);
                await refreshConfiguration();
              }}
            />
          )}
        </AnimatePresence>
      </main>
    </MotionConfig>
  );
}
