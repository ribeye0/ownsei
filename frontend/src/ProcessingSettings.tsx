import { useState, type ReactNode } from "react";
import { t as ui } from "./i18n";
import { ExecutionSettings, type ExecutionOptions } from "./ExecutionSettings";
import { AsrFilterSettings, type AsrFilterOptions } from "./AsrFilterSettings";
import {
  TranslationSettings,
  translationDefaults,
  speechTranslation,
  optionsForTarget, qformersFor, qformerLabels, type QFormer,
  type TranslationOptions,
} from "./TranslationSettings";
import type { ManagedModel } from "./useModelCatalog";

export type ProcessingSettingsProps = {
  mode: string;
  asr: string;
  onAsr: (value: string) => void;
  translation: string;
  target: string;
  onTranslation: (value: string) => void;
  options: TranslationOptions;
  onOptions: (value: TranslationOptions) => void;
  execution: ExecutionOptions;
  onExecution: (value: ExecutionOptions) => void;
  asrFilter: AsrFilterOptions;
  onAsrFilter: (value: AsrFilterOptions) => void;
  catalog: ManagedModel[];
  disabled: boolean;
  children?: ReactNode;
};

/** Shared by single-track and batch processing; language/style tools remain caller-owned. */
export function ProcessingSettings({
  mode,
  asr,
  onAsr,
  translation,
  target,
  onTranslation,
  options,
  onOptions,
  execution,
  onExecution,
  asrFilter,
  onAsrFilter,
  catalog,
  disabled,
  children,
}: ProcessingSettingsProps) {
  const [showDevices, setShowDevices] = useState(false);
  const installed = catalog.find(model => model.id === speechTranslation)?.qformers ?? [];
  return (
    <>
      {mode !== "translate" && mode !== "speech_translate" && (
        <label>
          {ui("轉錄模型")}
          <select
            disabled={disabled}
            value={asr}
            onChange={(e) => onAsr(e.target.value)}
          >
            {catalog
              .filter((m) => m.role === "asr")
              .map((m) => (
                <option key={m.id} value={m.id}>
                  {ui(m.name)}
                </option>
              ))}
          </select>
        </label>
      )}
      {mode !== "transcribe" && (
        <>
          <label>
            {ui("翻譯模型")}
            <select
              disabled={disabled || mode === "speech_translate"}
              value={translation}
              onChange={(e) => {
                onTranslation(e.target.value);
                onOptions(translationDefaults(e.target.value));
              }}
            >
              {catalog
                .filter((m) => m.role === "translation" && m.target_languages?.includes(target))
                .map((m) => (
                  <option key={m.id} value={m.id}>
                    {ui(m.name)}
                  </option>
                ))}
            </select>
          </label>
          {children}
          {translation === speechTranslation && (
            <label>
              Q-Former
              <select
                disabled={disabled}
                value={optionsForTarget(options, translation, target, installed).qformer}
                onChange={e => onOptions({...options, qformer: e.target.value as QFormer})}
              >
                {qformersFor(target).filter((choice, index) => index === 0 || installed.includes(choice)).map(choice => (
                  <option key={choice} value={choice} disabled={!installed.includes(choice)}>
                    {ui(qformerLabels[choice])}{installed.includes(choice) ? "" : ui("（未安裝）")}
                  </option>
                ))}
              </select>
              {!installed.includes(qformersFor(target)[0]) && (
                <small>{ui("可在模型管理下載正式版繁簡模型包。")}</small>
              )}
            </label>
          )}
          {mode === "speech_translate" && <small>{ui("FireRed VAD 依聲音切段，S2TT 直接產生中文字幕。專案術語作為聽譯提示。")}</small>}
          <TranslationSettings
            english={target === "en"}
            audioOnly={mode === "speech_translate"}
            value={options}
            onChange={onOptions}
            disabled={disabled}
          />
        </>
      )}
      <details className="device-disclosure" onToggle={e => setShowDevices(e.currentTarget.open)}>
        <summary>{mode === "translate" || mode === "speech_translate" ? ui("運算裝置") : ui("運算裝置與語音偵測")}</summary>
        {showDevices && <>
          <ExecutionSettings
            value={execution}
            onChange={onExecution}
            mode={mode}
            speechModel={translation === speechTranslation}
            disabled={disabled}
          />
          {mode !== "translate" && mode !== "speech_translate" && (
            <AsrFilterSettings
              execution={execution}
              onExecution={onExecution}
              value={asrFilter}
              onChange={onAsrFilter}
              disabled={disabled}
            />
          )}
        </>}
      </details>
    </>
  );
}
