import { useState, type ComponentProps } from "react";
import type { Configuration, ModelOptions, ServiceDiagnostic } from "@/lib/api";
import { Dialog } from "@/components/dialog";
import { ProviderSetup } from "@/components/provider-setup";
import { Banner, Button, Switch } from "@/components/ui";
import { Icon } from "@/components/icons";
import { MAX_RUN_TOKENS, budgetOptions, type Settings } from "./settings";
import { useHistoryImport } from "./use-history-import";
import { useSettingsSave } from "./use-settings-save";
import { useConfiguration } from "./use-configuration";
import { RetrievalOptions } from "./retrieval-options";
import { ModelSelection } from "./model-selection";
import { useTheme, type ThemeChoice } from "./theme";

export type SettingsSection = "defaults" | "providers" | "models" | "appearance";

const sections: { id: SettingsSection; label: string }[] = [
  { id: "defaults", label: "Research defaults" },
  { id: "providers", label: "Search providers" },
  { id: "models", label: "Models" },
  { id: "appearance", label: "Appearance" },
];

function Segmented<T extends string | number>({
  label,
  value,
  options,
  onChange,
  disabled,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          type="button"
          key={String(option.value)}
          aria-pressed={value === option.value}
          disabled={disabled}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

type PanelProps = Omit<ComponentProps<typeof SettingsContent>, "save">;

export function AdvancedPanel(props: PanelProps) {
  return props.settings.settingsVersion
    ? <DraftPanel {...props} />
    : <SettingsContent {...props} />;
}

function DraftPanel(props: PanelProps) {
  const [draft, setDraft] = useState(props.settings);
  const [error, setError] = useState("");
  const [offline, setOffline] = useState(false);
  const { saving, submit, saveError, canClose } = useSettingsSave(
    draft, props.settings.revision, saved => {
      props.onSettings(saved);
      props.onClose();
    },
  );
  const { configuration, refreshConfiguration } = useConfiguration(draft, setDraft, setOffline, setError);
  const unresolved = Object.values(draft.stageModels).some(id =>
    !props.modelOptions.choices.some(choice => choice.id === id && !choice.unavailable_reason));
  const blocked = configuration?.stage_checks?.find(check =>
    check.status === "blocked" && check.resource !== "credential");
  const unsupportedRetrieval = draft.seedExpansionEnabled &&
    draft.citationProviders?.some(id => !props.modelOptions.citation_providers?.some(p => p.id === id && p.available));
  const firecrawlCost = draft.firecrawlMaxCostUsd ?? "0";
  const invalidFirecrawlCost = !/^\d+(?:\.\d+)?$/.test(firecrawlCost) ||
    !Number.isFinite(Number(firecrawlCost)) || Number(firecrawlCost) > 20;
  const disabled = invalidFirecrawlCost || props.active || unresolved || !!blocked || !!unsupportedRetrieval || offline || !configuration?.stage_checks;
  return <SettingsContent {...props} settings={draft}
    configuration={configuration}
    active={props.active || saving}
    onClose={() => { if (canClose()) props.onClose(); }}
    onSettings={setDraft}
    onImportedDatabase={dbPath => setDraft(current => ({...current, dbPath, runId: ""}))}
    onProvidersSaved={async message => {
      await Promise.all([props.onProvidersSaved(message), refreshConfiguration()]);
    }}
    save={{
      submit: async () => { if (!disabled) await submit(); },
      saving, disabled, retry: offline ? refreshConfiguration : undefined,
      message: saveError || error || (invalidFirecrawlCost ? "Enter a Firecrawl estimate from 0 to 20 USD." : offline ? "Could not check settings." : unresolved ?
        "Replace retired or unavailable choices in Models." : unsupportedRetrieval ?
        "Review unavailable retrieval and citation options in Research defaults." : blocked && "Review the spending and token limits in Models."),
    }}
  />;
}

function SettingsContent({
  settings,
  configuration,
  modelOptions,
  active,
  initialSection,
  lessMotion,
  onLessMotion,
  onSettings,
  onImportedDatabase,
  onClose,
  onService,
  onProvidersSaved,
  save,
}: {
  save?: { submit: () => Promise<void>; saving: boolean; disabled: boolean; message?: string; retry?: () => Promise<void> };
  settings: Settings;
  configuration: Configuration | null;
  modelOptions: ModelOptions;
  active: boolean;
  initialSection?: SettingsSection;
  lessMotion: boolean;
  onLessMotion: (value: boolean) => void;
  onSettings: (settings: Settings) => void;
  onImportedDatabase: (database: string) => void;
  onClose: () => void;
  onService: (action: "start" | "stop") => void;
  onProvidersSaved: (message: string) => Promise<void>;
}) {
  const [section, setSection] = useState<SettingsSection>(
    initialSection ?? (configuration && !configuration.configured ? "providers" : "defaults"),
  );
  const [theme, setTheme] = useTheme();
  const { importing, importMessage, importDatabase } = useHistoryImport(settings.dbPath, active, onImportedDatabase);
  const update = <K extends keyof Settings>(key: K, value: Settings[K]) => onSettings({ ...settings, [key]: value });
  const setupNeeded = Boolean(configuration && !configuration.configured);
  return (
    <Dialog title="Settings" onClose={onClose} wide>
      <div className={save ? "settings-layout settings-draft" : "settings-layout"}>
        <nav className="settings-nav" aria-label="Settings sections">
          {sections.map((item) => (
            <button
              type="button"
              key={item.id}
              aria-current={section === item.id ? "page" : undefined}
              className="settings-nav-item"
              onClick={() => setSection(item.id)}
            >
              {item.label}
              {item.id === "providers" && setupNeeded && <span className="attention-dot" aria-hidden="true" title="Needs attention" />}
            </button>
          ))}
        </nav>
        <div className="settings-body">
          {active && !save?.saving && (
            <Banner tone="info" title="Settings are locked while research runs">
              <p>Changes would not apply to the run in progress. They unlock when it finishes or is cancelled.</p>
            </Banner>
          )}

          {section === "defaults" && (
            <section className="settings-section" aria-labelledby="settings-defaults">
              <h3 id="settings-defaults">Research defaults</h3>
              <p className="subtle">{save
                ? "Set the model budget in Models. Choose a direction when starting research."
                : "Direction and spend cap are chosen on the New research page for each run."}</p>
              <div className="setting">
                <div className="setting-copy">
                  <strong>Sources per side, per round</strong>
                  <span>How many readable sources to aim for. Unreadable sources are replaced within the run limits.</span>
                </div>
                <Segmented
                  label="Sources to examine"
                  value={settings.sourceTarget}
                  options={([5, 10, 20, 30] as const).map((value) => ({ value, label: String(value) }))}
                  onChange={(value) => update("sourceTarget", value)}
                  disabled={active}
                />
              </div>
              <div className="setting">
                <div className="setting-copy">
                  <strong>Search depth</strong>
                  <span>How many results to request for ranking. Providers may return fewer.</span>
                </div>
                <Segmented
                  label="Metadata search depth"
                  value={settings.metadataDepth}
                  options={([10, 20, 30, 50] as const).map((value) => ({ value, label: String(value) }))}
                  onChange={(value) => update("metadataDepth", value)}
                  disabled={active}
                />
              </div>
              <Switch
                label="Expand from strong papers"
                description="Follow citations from strong scholarly papers to find related work."
                checked={settings.seedExpansionEnabled}
                onChange={(value) => update("seedExpansionEnabled", value)}
                disabled={active}
              />
              {save && <RetrievalOptions settings={settings} modelOptions={modelOptions} onSettings={onSettings} disabled={active} />}
              {!save && <Switch
                label="Crossref metadata enrichment"
                description="Check DOI details for sources found. Crossref provides metadata only, not evidence."
                checked={settings.useCrossref}
                onChange={(value) => update("useCrossref", value)}
                disabled={active}
              />}
              <div className="setting">
                <div className="setting-copy">
                  <strong>Scholarly search style</strong>
                  <span>Automatic picks a supported style within the same request budget.</span>
                </div>
                <div className="select">
                  <select
                    aria-label="Scholarly search style"
                    value={settings.scholarlySearchMode}
                    disabled={active}
                    onChange={(event) => update("scholarlySearchMode", event.target.value as Settings["scholarlySearchMode"])}
                  >
                    <option value="lexical">Keyword based</option>
                    <option value="semantic" disabled={!settings.useOpenAlex}>Meaning based (OpenAlex)</option>
                    <option value="auto">Automatic</option>
                  </select>
                  <Icon name="chevronDown" />
                </div>
              </div>
              <details className="disclosure advanced-details">
                <summary><span className="disclosure-summary">Advanced limits & history import</span></summary>
                <div className="disclosure-body settings-grid">
                  <label className="field">
                    <span>Token ceiling</span>
                    <input type="number" min="1" max={MAX_RUN_TOKENS} value={settings.maxTokens} disabled={active}
                      onChange={(event) => update("maxTokens", Number(event.target.value))} />
                  </label>
                  <label className="field">
                    <span>Call ceiling</span>
                    <input type="number" min="1" max="160" value={settings.maxCalls} disabled={active}
                      onChange={(event) => update("maxCalls", Number(event.target.value))} />
                  </label>
                  <div className="field">
                    <label htmlFor="resume-run-id">
                      <span>Run ID <span>optional</span></span>
                      <input id="resume-run-id" type="text" value={settings.runId} disabled={active || importing} aria-describedby="run-id-hint"
                        onChange={(event) => update("runId", event.target.value)}
                        placeholder="Created automatically" />
                    </label>
                    <small className="field-hint" id="run-id-hint">To resume a specific run, use Resume on that run&rsquo;s page.</small>
                  </div>
                  <label className="field full">
                    <span>SQLite database</span>
                    <input type="text" value={settings.dbPath} disabled={active || importing}
                      onChange={(event) => update("dbPath", event.target.value)} />
                  </label>
                  <div className="full row">
                    <Button disabled={active || importing || !settings.dbPath} onClick={() => void importDatabase()}>
                      {importing ? "Importing saved research…" : "Import this database into app storage"}
                    </Button>
                    {importMessage && <p role="status">{importMessage}</p>}
                  </div>
                </div>
              </details>
              <PageReader service={configuration?.service ?? null} active={active} onService={onService} />
            </section>
          )}

          {section === "providers" && (
            <section className="settings-section" aria-labelledby="settings-providers">
              <h3 id="settings-providers">Search providers and keys</h3>
              <ProviderSetup
                configuration={configuration}
                selectedProviders={{
                  use_serpsearch: settings.useSerpSearch,
                  use_exa: settings.useExa,
                  use_openalex: settings.useOpenAlex,
                  use_arxiv: settings.useArxiv,
                  use_pubmed: settings.usePubmed,
                  use_brave: settings.useBrave,
                  use_serper: settings.useSerper,
                  use_serper_scholar: settings.useSerperScholar,
                }}
                stageModels={settings.stageModels}
                settings={settings}
                onSettings={onSettings}
                locked={active}
                onSaved={onProvidersSaved}
              />
            </section>
          )}

          {section === "models" && (
            <section className="settings-section" aria-labelledby="settings-models">
              <div className="settings-model-heading">
                <h3 id="settings-models">Models</h3>
                {save && <label>
                  <span>Model budget per run</span>
                  <select value={settings.maxCost} disabled={active}
                    onChange={event => update("maxCost", event.target.value)}>
                    {budgetOptions(settings.maxCost).map(cost => <option key={cost} value={cost}>{"$" + cost}</option>)}
                  </select>
                </label>}
              </div>
              {!save && <p className="subtle">Each research step can use a different model. The defaults suit most claims.</p>}
              <ModelSelection
                checks={configuration?.stage_checks}
                idPrefix="stage-model"
                settings={settings}
                modelOptions={modelOptions}
                onSettings={onSettings}
                disabled={active}
              />
            </section>
          )}

          {section === "appearance" && (
            <section className="settings-section" aria-labelledby="settings-appearance">
              <h3 id="settings-appearance">Appearance</h3>
              <Switch label="Reduce motion" description="Pause automatic examples and reduce movement for this session." checked={lessMotion} onChange={onLessMotion} />
              <div className="setting">
                <div className="setting-copy">
                  <strong>Theme</strong>
                  <span>System follows your computer&rsquo;s light or dark setting.</span>
                </div>
                <Segmented<ThemeChoice>
                  label="Theme"
                  value={theme}
                  options={[{ value: "system", label: "System" }, { value: "light", label: "Light" }, { value: "dark", label: "Dark" }]}
                  onChange={setTheme}
                />
              </div>
            </section>
          )}
        </div>
      </div>
      {save && <div className="settings-actions">
        {save.message && <span role="alert">{save.message}</span>}
        {save.retry && <Button onClick={() => void save.retry?.()}>Retry check</Button>}
        <Button onClick={onClose} disabled={save.saving}>Cancel</Button>
        <Button variant="primary" disabled={active || importing || save.disabled}
          onClick={() => void save.submit()}>{save.saving ? "Saving…" : "Save settings"}</Button>
      </div>}
    </Dialog>
  );
}

/** The local page reader (Wigolo), described in plain words. */
export function PageReader({
  service,
  active,
  onService,
}: {
  service: ServiceDiagnostic | null;
  active: boolean;
  onService: (action: "start" | "stop") => void;
}) {
  const ready = Boolean(service?.wigolo_ready);
  const state = ready ? "Ready" : !service ? "Not responding" : service.state === "starting" ? "Starting" : "Stopped";
  return (
    <div className="setting page-reader">
      <div className="setting-copy">
        <strong>Page reader: {state}</strong>
        <span>The local tool that opens and reads source pages. It starts automatically when research begins. External page-reading fallback is unavailable.</span>
      </div>
      <Button size="sm" disabled={active || service?.state === "wrong_service"} onClick={() => onService(ready ? "stop" : "start")}>
        {ready ? "Stop page reader" : "Start page reader"}
      </Button>
    </div>
  );
}
