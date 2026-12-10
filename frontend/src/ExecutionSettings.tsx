import { readPreference, writePreference } from "./interfacePreferences";
import { useEffect, useState } from "react";
import { api } from "./api";
import { t as ui } from "./i18n";
export type ExecutionOptions = {
  asr_device: string;
  llm_device: string;
  vad_engine: string;
};
const defaults: ExecutionOptions = {
  asr_device: "auto",
  llm_device: "auto",
  vad_engine: "firered",
};
type Inventory = Record<
  "speech" | "llama" | "s2tt",
  { devices: { id: string; name: string }[]; error: string | null }
>;
export function useExecution() {
  const [value, setValue] = useState<ExecutionOptions>(() => {
    try {
      const stored = JSON.parse(readPreference("ownsei:vulkan:execution:v1") || "{}");
      return {
        asr_device: stored.asr_device ?? defaults.asr_device,
        llm_device: stored.llm_device ?? defaults.llm_device,
        vad_engine: stored.vad_engine === "none" ? "none" : defaults.vad_engine,
      };
    } catch {
      return defaults;
    }
  });
  useEffect(
    () =>
      writePreference("ownsei:vulkan:execution:v1", JSON.stringify(value)),
    [value],
  );
  return [value, setValue] as const;
}
export function ExecutionSettings({
  value,
  onChange,
  mode,
  disabled = false,
  speechModel = false,
}: {
  value: ExecutionOptions;
  onChange: (v: ExecutionOptions) => void;
  mode: string;
  disabled?: boolean;
  speechModel?: boolean;
}) {
  const [inventory, setInventory] = useState<Inventory | null>(null),
    [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    void api<Inventory>("/devices", "GET", undefined, {
      signal: controller.signal,
      timeoutMs: 30000,
    })
      .then(setInventory)
      .catch((e) => {
        if (!controller.signal.aborted) setError(String(e));
      });
    return () => controller.abort();
  }, []);
  const select = (
    key: "asr_device" | "llm_device",
    engine: "speech" | "llama" | "s2tt",
    label: string,
  ) => (
    <label>
      {ui(label)}
      <select
        disabled={disabled}
        value={value[key]}
        onChange={(e) => onChange({ ...value, [key]: e.target.value })}
      >
        <option value="auto">{ui("自動（優先 GPU）")}</option>
        {inventory?.[engine].devices.map((d) => (
          <option value={d.id} key={d.id}>
            {d.id} · {d.name}
          </option>
        ))}
        {value[key] !== "auto" &&
          !inventory?.[engine].devices.some((d) => d.id === value[key]) && (
            <option value={value[key]}>
              {value[key]} · {ui("尚未確認可用")}
            </option>
          )}
      </select>
      {inventory?.[engine].error && (
        <small className="error">{inventory[engine].error}</small>
      )}
    </label>
  );
  return (
    <fieldset className="execution-settings">
      <legend>{ui("運算裝置")}</legend>
      {mode !== "translate" && mode !== "speech_translate" && select("asr_device", "speech", "轉錄裝置（speech.cpp）")}
      {mode !== "transcribe" &&
        select("llm_device", speechModel ? "s2tt" : "llama", "翻譯與人物整理裝置（llama.cpp）")}
      {error && <p className="error">{error}</p>}
    </fieldset>
  );
}
