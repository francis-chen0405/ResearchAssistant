import type { CitationProvider, ModelOptions } from "@/lib/api";
import type { Settings } from "./settings";
import styles from "./v3-options.module.css";

export function RetrievalOptions({
  settings,
  modelOptions,
  onSettings,
  disabled,
}: {
  settings: Settings;
  modelOptions: ModelOptions;
  onSettings: (settings: Settings) => void;
  disabled: boolean;
}) {
  const selected = settings.citationProviders ?? [];
  const providers = modelOptions.citation_providers ?? [];
  const sharedReason = providers.length && providers.every(provider =>
    !provider.available && provider.reason === providers[0].reason) ? providers[0].reason : "";
  return (
    <div className={styles.retrieval}>
      <label>
        <input
          type="checkbox"
          checked={settings.semanticRetrieval ?? false}
          disabled={disabled}
          onChange={(event) => onSettings({ ...settings, semanticRetrieval: event.target.checked })}
        />
        <span>Semantic retrieval</span>
      </label>
      <small>{settings.semanticRetrieval
        ? "Use local semantic and keyword retrieval when available."
        : "Use local keyword retrieval."}</small>
      <label>
        <span>Firecrawl maximum estimated cost (USD)</span>
        <input
          type="text"
          inputMode="decimal"
          value={settings.firecrawlMaxCostUsd ?? "0"}
          disabled={disabled}
          onChange={(event) => onSettings({ ...settings, firecrawlMaxCostUsd: event.target.value })}
        />
      </label>
      <small>Zero disables paid fallback. A positive amount permits one fallback request
        using your saved Firecrawl key. Enter a conservative estimate of its maximum charge.</small>
      <fieldset disabled={disabled || !settings.seedExpansionEnabled}>
        <legend>Citation providers</legend>
        {!settings.seedExpansionEnabled && <p>Enable citation expansion to change these permissions.</p>}
        {sharedReason && <p>{sharedReason}</p>}
        {providers.map((provider) => (
          <div key={provider.id}>
            <label>
              <input
                type="checkbox"
                checked={selected.includes(provider.id)}
                disabled={!provider.available && !selected.includes(provider.id)}
                onChange={(event) => {
                  const citationProviders: CitationProvider[] = event.target.checked
                    ? [...selected, provider.id]
                    : selected.filter((id) => id !== provider.id);
                  onSettings({ ...settings, citationProviders });
                }}
              />
              <span>{provider.label}{!provider.available && " — unavailable"}</span>
            </label>
            {!provider.available && !sharedReason && <small>{provider.reason}</small>}
          </div>
        ))}
      </fieldset>
    </div>
  );
}
