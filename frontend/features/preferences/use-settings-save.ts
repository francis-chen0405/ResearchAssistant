import { useLayoutEffect, useRef, useState } from "react";
import { researchApi } from "@/lib/api";
import type { Settings } from "./settings";

/** A completed write may publish only to the editor that submitted that draft. */
export function useSettingsSave(
  draft: Settings,
  revision: number | undefined,
  onSaved: (settings: Settings) => void,
) {
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const pending = useRef(false);
  const owner = useRef<{ draft: Settings; revision?: number } | null>(null);
  useLayoutEffect(() => {
    owner.current = { draft, revision };
    return () => { owner.current = null; };
  }, [draft, revision]);

  const submit = async () => {
    const editor = owner.current;
    if (pending.current || editor?.draft !== draft || editor.revision !== revision) return;
    if (revision !== draft.revision) {
      setSaveError("Settings changed elsewhere. Reload before saving.");
      return;
    }
    pending.current = true;
    setSaving(true);
    setSaveError("");
    try {
      const { runId, ...preferences } = draft;
      const saved = await researchApi.savePreferences(preferences);
      if (owner.current !== editor) {
        // The file has advanced. The newer edit must not be replaced by this response.
        if (owner.current) setSaveError("Your draft changed during save. Reload before saving again.");
        return;
      }
      if (saved.revision !== (draft.revision ?? 0) + 1)
        throw new Error("Unexpected settings revision. Reload before saving.");
      onSaved({ ...saved, runId });
    } catch (reason) {
      if (owner.current === editor)
        setSaveError(reason instanceof Error ? reason.message : "Could not save settings.");
    } finally {
      pending.current = false;
      if (owner.current) setSaving(false);
    }
  };

  return { submit, saving, saveError, canClose: () => !pending.current };
}
