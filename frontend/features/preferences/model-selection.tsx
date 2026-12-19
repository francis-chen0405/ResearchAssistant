import { useState } from "react";
import {
  STAGE_MODEL_KEYS,
  type ModelChoiceId,
  type ModelOptions,
  type StageModelKey,
} from "@/lib/api";
import type { ApiSchemas } from "@/lib/generated/api-contracts";
import { type Settings, providerRequirement, stageLabels } from "./settings";
import styles from "./v3-options.module.css";

const v3StageLabels: Record<StageModelKey, string> = {
  planner: "Planner", scout: "Scout", gap_analysis: "Research Director",
  search_agent: "Search Agent", source_selection: "Source Selection",
  extractor: "Exact Extractor", analyst: "Evidence Analyst",
};

const effortOrder = ["low", "medium", "high", "xhigh", "max"] as const;
const effortLabel: Record<string, string> = {
  low: "Low", medium: "Medium", high: "High", xhigh: "XHigh", max: "Max",
};

// Keep the exact Decimal value while removing excess padding from wire amounts.
function displayCheck(message: string) {
  return message.replace(/(\$\d+\.\d{2}\d*?)0+(?!\d)/g, "$1");
}

export function ModelSelection({
  settings,
  modelOptions,
  onSettings,
  disabled,
  idPrefix,
  checks,
}: {
  settings: Settings;
  modelOptions: ModelOptions;
  onSettings: (settings: Settings) => void;
  disabled: boolean;
  idPrefix: string;
  checks?: ApiSchemas["StagePreflight"][];
}) {
  const [disclosures, setDisclosures] = useState<Partial<Record<StageModelKey, string>>>({});
  if (!modelOptions.catalog_version) {
    return (
      <div className="model-selection">
        <p className="provider-options-note">
          {providerRequirement(settings.stageModels)}
        </p>
        {STAGE_MODEL_KEYS.map((stage) => (
          <label className="model-selection-row" key={stage}>
            <span>{stageLabels[stage]}</span>
            <select
              id={`${idPrefix}-${stage}`}
              disabled={disabled}
              value={settings.stageModels[stage]}
              onChange={(event) =>
                onSettings({
                  ...settings,
                  stageModels: {
                    ...settings.stageModels,
                    [stage]: event.target.value as ModelChoiceId,
                  },
                })
              }
            >
              {modelOptions.choices.map((choice) => (
                <option key={choice.id} value={choice.id}>
                  {choice.label}
                </option>
              ))}
            </select>
          </label>
        ))}
      </div>
    );
  }

  const models = modelOptions.choices.filter(
    (choice, index, all) => all.findIndex((other) => other.model === choice.model) === index,
  );
  const selectChoice = (stage: StageModelKey, id: ModelChoiceId) => {
    onSettings({ ...settings, stageModels: { ...settings.stageModels, [stage]: id } });
  };

  return (
    <div className={styles.models}>
      <div className={styles.guidance}>
        <p className="provider-options-note">{providerRequirement(settings.stageModels)}</p>
        {checks?.some(check => check.status === "conditional") && (
          <details>
            <summary>Request limits</summary>
            <p>Input ceilings before other spending. Individual stages can have tighter limits. Each call is checked again before sending.</p>
            <dl>
              {STAGE_MODEL_KEYS.map(stage => {
                const key = stage === "gap_analysis" ? "research_director" : stage;
                const check = checks.find(item => item.stage === key && item.choice === settings.stageModels[stage]);
                return check?.status === "conditional" && (
                  <div key={stage}>
                    <dt>{v3StageLabels[stage]}</dt>
                    <dd>{check.max_input_tokens?.toLocaleString("en-US")} tokens · {
                      check.resource === "cost" ? "model budget" :
                      check.resource === "tokens" ? "token ceiling" : "context window"
                    }</dd>
                  </div>
                );
              })}
            </dl>
          </details>
        )}
      </div>
      {STAGE_MODEL_KEYS.map((stage) => {
        const stageLabel = v3StageLabels[stage];
        const id = settings.stageModels[stage];
        const selected = modelOptions.choices.find((choice) => choice.id === id);
        const choices = selected ? modelOptions.choices.filter((choice) => choice.model === selected.model) : [];
        const checksForChoice = checks?.filter((check) =>
          check.stage === (stage === "gap_analysis" ? "research_director" : stage) &&
          check.choice === id && check.status === "blocked" && check.resource !== "model",
        ) ?? [];
        const descriptionId = `${idPrefix}-${stage}-description`;
        return (
          <div className={styles.modelRow} key={stage}>
            <span className={styles.stage}>{stageLabel}</span>
            <label className={styles.field}>
              <select
                aria-label={`${stageLabel} model`}
                aria-describedby={descriptionId}
                disabled={disabled}
                value={selected?.model ?? ""}
                onChange={(event) => {
                  const options = modelOptions.choices.filter((choice) =>
                    choice.model === event.target.value && !choice.unavailable_reason,
                  );
                  const previousEffort = selected?.reasoning_effort ?? modelOptions.retired_efforts?.[id];
                  const preferred = modelOptions.choices.find((choice) => choice.id === modelOptions.defaults[stage]);
                  const next = options.find((choice) => choice.reasoning_effort === previousEffort)
                    ?? options.find((choice) => choice.fixed_thinking)
                    ?? options.find((choice) => choice.reasoning_effort === preferred?.reasoning_effort)
                    ?? effortOrder.map((effort) => options.find((choice) => choice.reasoning_effort === effort)).find(Boolean);
                  if (!next) return;
                  const nextEffort = next.reasoning_effort;
                  const changed = previousEffort !== nextEffort || !!selected?.fixed_thinking !== next.fixed_thinking;
                  setDisclosures((current) => ({
                    ...current,
                    [stage]: changed
                      ? `Reasoning changed from ${previousEffort ? effortLabel[previousEffort] : "fixed thinking"} to ${nextEffort ? effortLabel[nextEffort] : "fixed thinking"}. Review before saving.`
                      : undefined,
                  }));
                  selectChoice(stage, next.id);
                }}
              >
                {!selected && <option value="" disabled>Choose a replacement</option>}
                {models.map((model) => {
                  const available = modelOptions.choices.some((choice) => choice.model === model.model && !choice.unavailable_reason);
                  return <option key={model.model} value={model.model} disabled={!available}>
                    {model.label}{!available && model.unavailable_reason ? ` — ${model.unavailable_reason}` : ""}
                  </option>;
                })}
              </select>
            </label>
            {selected?.fixed_thinking ? (
              <div className={styles.field}>Fixed thinking</div>
            ) : selected && (
              <label className={styles.field}>
                <select aria-label={`${stageLabel} reasoning`} aria-describedby={descriptionId} disabled={disabled} value={selected.reasoning_effort ?? ""}
                  onChange={(event) => {
                    const next = choices.find((choice) => choice.reasoning_effort === event.target.value && !choice.unavailable_reason);
                    if (next) {
                      setDisclosures((current) => ({ ...current, [stage]: undefined }));
                      selectChoice(stage, next.id);
                    }
                  }}>
                  {effortOrder.map((effort) => choices.find((choice) => choice.reasoning_effort === effort)).filter((choice) => choice !== undefined).map((choice) => (
                    <option key={choice.id} value={choice.reasoning_effort ?? ""} disabled={!!choice.unavailable_reason}>
                      {effortLabel[choice.reasoning_effort ?? ""]}{choice.unavailable_reason ? ` — ${choice.unavailable_reason}` : ""}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <div className={styles.notices} id={descriptionId} aria-live="polite">
              {!selected && <p>Replace the retired model {id} before saving.</p>}
              {selected?.unavailable_reason && <p>{selected.unavailable_reason}</p>}
              {disclosures[stage] && <p>{disclosures[stage]}</p>}
              {checksForChoice.map((check, index) => <p key={`${check.status}-${index}`}>{displayCheck(check.message)}</p>)}
            </div>
          </div>
        );
      })}
    </div>
  );
}
