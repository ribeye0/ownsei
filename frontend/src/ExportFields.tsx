import type { ReactNode } from "react";
import type { ExportPreferences } from "./exportPreferences";
import { t as ui } from "./i18n";

export function ExportFields({
  value,
  onChange,
  busy = false,
  hasChinese = true,
  requireSelection = false,
  destinationPreview,
}: {
  value: ExportPreferences;
  onChange: (next: ExportPreferences) => void;
  busy?: boolean;
  hasChinese?: boolean;
  requireSelection?: boolean;
  destinationPreview?: ReactNode;
}) {
  const {
    languages,
    formats,
    chinese,
    languageTag,
    destination,
    overwrite,
    clearCache,
  } = value;
  const toggle = (items: string[], value: string) =>
    items.includes(value)
      ? items.filter((v) => v !== value)
      : [...items, value];
  return (
    <>
      <fieldset disabled={busy}>
        <legend>{ui("語言")}</legend>
        {[
          ["ja", ui("日文")],
          ["zh", ui("所選譯文")],
          ["bilingual", ui("雙語（日文在上）")],
        ].map(([id, label]) => (
          <label className="check" key={id}>
            <input
              type="checkbox"
              disabled={
                requireSelection &&
                languages.length === 1 &&
                languages.includes(id)
              }
              checked={languages.includes(id)}
              onChange={() => {
                onChange({ ...value, languages: toggle(languages, id) });
              }}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <fieldset disabled={busy}>
        <legend>{ui("格式")}</legend>
        {[
          ["vtt", ui("VTT（預設）")],
          ["srt", "SRT"],
          ["lrc", "LRC"],
          ["ass", "ASS"],
          ["txt", "TXT"],
          ["jsonl", ui("JSONL（原始資料與診斷）")],
        ].map(([id, label]) => (
          <label className="check" key={id}>
            <input
              type="checkbox"
              disabled={
                requireSelection && formats.length === 1 && formats.includes(id)
              }
              checked={formats.includes(id)}
              onChange={() => {
                onChange({ ...value, formats: toggle(formats, id) });
              }}
            />
            {label}
          </label>
        ))}
      </fieldset>
      {formats.includes("lrc") && (
        <small>
          {ui("LRC 僅記錄開始時間，不包含結束時間；雙語同列，以「 / 」分隔。")}
        </small>
      )}
      {hasChinese && (
        <>
          <label>
            {ui("中文字體轉換")}
            <select
              aria-label={ui("中文字體轉換")}
              value={chinese}
              disabled={busy}
              onChange={(e) => {
                onChange({ ...value, chinese: e.target.value });
              }}
            >
              <option value="as-result">{ui("保留所選結果")}</option>
              <option value="zh-Hant">{ui("轉成繁體中文")}</option>
              <option value="zh-Hans">{ui("轉成簡體中文")}</option>
            </select>
          </label>
          <small>
            {ui(
              "繁簡轉換不重跑模型，不修改原稿。JSONL 保留原始資料；缺譯或時間異常會列出原因，有效日文可獨立匯出",
            )}
          </small>
        </>
      )}
      <label className="check">
        <input
          type="checkbox"
          disabled={busy}
          checked={languageTag}
          onChange={(e) => {
            onChange({ ...value, languageTag: e.target.checked });
          }}
        />
        {ui("檔名加入語言標註（ja／zh-tw／zh-cn／en）")}
      </label>
      <small>
        {ui(
          "預設完整保留原音檔檔名，只更換副檔名；多種語言或同名音軌以子資料夾區分，不修改檔名。",
        )}
      </small>
      <label>
        {ui("匯出位置")}
        <select
          aria-label={ui("匯出位置")}
          value={destination}
          disabled={busy}
          onChange={(e) => {
            onChange({ ...value, destination: e.target.value });
          }}
        >
          <option value="download">{ui("提供下載（檔案位於頁面下方）")}</option>
          <option value="source">{ui("同時寫入原音檔目錄")}</option>
          <option value="sub">{ui("同時寫入原音檔目錄的 sub 子目錄")}</option>
        </select>
      </label>
      {destination !== "download" && (
        <>
          {destinationPreview}
          <label className="check">
            <input
              type="checkbox"
              disabled={busy}
              checked={overwrite}
              onChange={(e) => {
                onChange({ ...value, overwrite: e.target.checked });
              }}
            />
            {ui("覆寫已有的同名字幕檔案")}
          </label>
          <small>
            {overwrite
              ? ui("已啟用覆寫：同名檔案會被取代，包含目錄內已有的人工字幕。")
              : ui("預設保留已有的同名檔案；未寫入的項目仍可下載。")}
          </small>
        </>
      )}
      <label className="check">
        <input
          type="checkbox"
          disabled={busy}
          checked={clearCache}
          onChange={(e) => onChange({ ...value, clearCache: e.target.checked })}
        />
        {ui("匯出成功後清理轉錄快取")}
      </label>
      <small>{ui("保留原音與字幕。下次重新轉錄時會重建音訊快取。")}</small>
    </>
  );
}
