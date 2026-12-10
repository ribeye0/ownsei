import { useEffect, useRef, useState, type ReactNode } from "react";
import { AsrFilterSettings, type AsrFilterOptions } from "./AsrFilterSettings";
import { ExecutionSettings, type ExecutionOptions } from "./ExecutionSettings";
import { ExportFields } from "./ExportFields";
import {
  loadExportPreferences,
  saveExportPreferences,
} from "./exportPreferences";
import { Icon } from "./Icon";
import { Modal } from "./Modal";
import { WorkspacePicker } from "./WorkspacePicker";
import { desktop } from "./desktop";
import { languageName, t as ui, uiMessage, type LocalePreference } from "./i18n";
import "./settings.css";

const sections = [
  {
    id: "interface",
    title: "介面與外觀",
    icon: "settings",
    terms: ["介面語言", "跟隨系統", "配色主題", "淺色", "深色", "跟隨播放"],
  },
  {
    id: "devices",
    title: "模型與裝置",
    icon: "models",
    terms: [
      "模型管理",
      "模型庫",
      "運算裝置",
      "下載模型",
      "GPU",
      "CPU",
      "Vulkan",
      "GGUF",
      "Haas",
      "Index",
    ],
  },
  {
    id: "speech",
    title: "語音偵測",
    icon: "wave",
    terms: [
      "轉錄前語音切分",
      "FireRedVAD",
      "語音判定門檻 ",
      "分句靜音",
      "最短語音",
      "前後保留",
      "區段最長秒數",
      "偵測最大增益",
      "啟用 FireRedVAD 台詞篩選",
    ],
  },
  {
    id: "translation",
    title: "翻譯與術語",
    icon: "book",
    terms: [
      "全局術語表",
      "專案術語表",
      "翻譯風格指引",
      "角色、稱謂與場景備註",
      "prompt",
      "上下文容量",
      "套用共享人物譯名記憶",
    ],
  },
  {
    id: "export",
    title: "字幕匯出",
    icon: "export",
    terms: [
      "語言",
      "格式",
      "匯出位置",
      "雙語（日文在上）",
      "中文字體轉換",
      "VTT",
      "SRT",
      "LRC",
      "ASS",
      "TXT",
      "JSONL",
      "sub",
      "覆寫已有的同名字幕檔案",
      "檔名加入語言標註（ja／zh-tw／zh-cn／en）",
      "匯出成功後清理轉錄快取",
    ],
  },
  {
    id: "workspace",
    title: "工作區與版本",
    icon: "folder",
    terms: ["選用既有工作區", "關於 Ownsei", "版本", "GitHub"],
  },
] as const;

type Tool = "models" | "global" | "settings" | "style" | "about" | "process";
type Props = {
  locale: LocalePreference;
  setLocale: (locale: LocalePreference) => void;
  theme: string;
  setTheme: (theme: string) => void;
  execution: ExecutionOptions;
  onExecution: (value: ExecutionOptions) => void;
  filter: AsrFilterOptions;
  onFilter: (value: AsrFilterOptions) => void;
  projectName?: string;
  trackAvailable: boolean;
  busy: boolean;
  version: string;
  followPlayback: boolean;
  onFollow: (value: boolean) => void;
  onOpen: (tool: Tool) => void;
  onClose: () => void;
};

function ToolLink({
  title,
  description,
  onClick,
  disabled,
}: {
  title: string;
  description?: string;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      className="settings-link"
      onClick={onClick}
      disabled={disabled}
    >
      <span>
        <strong>{title}</strong>
        {description && <small>{description}</small>}
      </span>
      <Icon name="chevron" />
    </button>
  );
}

export function SettingsPage(props: Props) {
  const [page, setPage] =
    useState<(typeof sections)[number]["id"]>("interface");
  const [query, setQuery] = useState("");
  const [exports, setExports] = useState(loadExportPreferences);
  const [error, setError] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const section = sections.find((item) => item.id === page)!;
  const words = query.trim().toLowerCase().split(/\s+/);
  const matches = sections.filter((item) => {
    const terms = [item.title, ...item.terms]
      .map((text) => ui(text).toLowerCase())
      .join(" ");
    return words.every((word) => terms.includes(word));
  });
  useEffect(() => {
    const notify = (event: Event) =>
      setError((event as CustomEvent<string>).detail);
    window.addEventListener("ownsei:settings-error", notify);
    return () => window.removeEventListener("ownsei:settings-error", notify);
  }, []);
  const select = (id: typeof page) => {
    setPage(id);
    setQuery("");
    requestAnimationFrame(() => {
      content.current?.scrollTo(0, 0);
      if (query.trim() && id === "speech") {
        const advanced = content.current?.querySelector("details");
        if (advanced) advanced.open = true;
      }
      heading.current?.focus();
    });
  };
  let fields: ReactNode;
  switch (page) {
    case "interface":
      fields = (
        <>
          <label className="settings-line">
            {ui("介面語言")}
            <select
              value={props.locale}
              onChange={(e) =>
                props.setLocale(e.target.value as LocalePreference)
              }
            >
              <option value="auto">{ui("跟隨系統")}</option>
              {(["zh-Hant", "zh-Hans", "en"] as const).map(language => (
                <option key={language} value={language}>{languageName(language)}</option>
              ))}
            </select>
          </label>
          <fieldset className="theme-options">
            <legend>{ui("配色主題")}</legend>
            {(["classic", "mocha"] as const).map((value) => (
              <label key={value} className="theme-option">
                <span
                  className="theme-preview"
                  data-preview={value}
                  aria-hidden="true"
                >
                  <i />
                  <i />
                  <i />
                </span>
                <span>
                  <input
                    type="radio"
                    name="settings-theme"
                    value={value}
                    checked={props.theme === value}
                    onChange={() => props.setTheme(value)}
                  />
                  {value === "classic" ? ui("淺色") : ui("深色")}
                </span>
              </label>
            ))}
          </fieldset>
          <label className="check">
            <input
              type="checkbox"
              checked={props.followPlayback}
              onChange={(e) => props.onFollow(e.target.checked)}
            />
            {ui("跟隨播放")}
          </label>
          <small>{ui("播放或跳轉時，字幕清單自動捲到當前台詞。")}</small>
        </>
      );
      break;
    case "devices":
      fields = (
        <>
          <ToolLink
            title={ui("模型管理")}
            description={ui("下載模型、查看容量或搬移模型庫。")}
            onClick={() => props.onOpen("models")}
          />
          <ExecutionSettings
            mode="run"
            value={props.execution}
            onChange={props.onExecution}
          />
        </>
      );
      break;
    case "speech":
      fields = (
        <AsrFilterSettings
          execution={props.execution}
          onExecution={props.onExecution}
          value={props.filter}
          onChange={props.onFilter}
        />
      );
      break;
    case "translation":
      fields = (
        <>
          <ToolLink
            title={ui("全局術語表")}
            description={ui("所有專案共用的譯名與用詞。")}
            onClick={() => props.onOpen("global")}
            disabled={props.busy}
          />
          <h4>
            {props.projectName
              ? ui("目前專案") + " · " + props.projectName
              : ui("選取專案後可編輯以下設定")}
          </h4>
          <ToolLink
            title={ui("翻譯風格指引")}
            onClick={() => props.onOpen("style")}
            disabled={!props.projectName || props.busy}
          />
          <ToolLink
            title={ui("專案術語與備註")}
            description={ui("專案術語優先於全局術語。")}
            onClick={() => props.onOpen("settings")}
            disabled={!props.projectName || props.busy}
          />
          <ToolLink
            title={ui("音軌處理設定")}
            description={ui("選擇翻譯模型、上下文容量及人物譯名記憶。")}
            onClick={() => props.onOpen("process")}
            disabled={!props.trackAvailable || props.busy}
          />
        </>
      );
      break;
    case "export":
      fields = (
        <>
          <p>{ui("這些預設會套用到下次匯出，匯出時仍可單次調整。")}</p>
          <ExportFields
            value={exports}
            requireSelection
            onChange={(next) => {
              setError("");
              setExports(next);
              void saveExportPreferences(next).catch((e) =>
                setError(String(e)),
              );
            }}
          />
        </>
      );
      break;
    case "workspace":
      fields = (
        <>
          {desktop && <WorkspacePicker />}
          <ToolLink
            title={ui("關於 Ownsei")}
            description={"Ownsei v" + props.version}
            onClick={() => props.onOpen("about")}
          />
        </>
      );
      break;
  }
  return (
    <Modal
      title={ui("設定")}
      className="settings-page"
      returnLabel={ui("返回工作區")}
      onClose={props.onClose}
    >
      <div className="settings-layout">
        <div className="settings-rail">
          <input
            data-initial-focus
            type="search"
            aria-label={ui("搜尋設定")}
            placeholder={ui("搜尋設定")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && query.trim() && matches.length)
                select(matches[0].id);
            }}
          />
          <nav aria-label={ui("設定分類")}>
            {sections.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => select(item.id)}
                aria-current={
                  !query.trim() && page === item.id ? "page" : undefined
                }
              >
                <Icon name={item.icon} />
                {ui(item.title)}
              </button>
            ))}
          </nav>
        </div>
        <div className="settings-content" ref={content}>
          <h3 tabIndex={-1} ref={heading}>
            {query.trim() ? ui("搜尋結果") : ui(section.title)}
          </h3>
          {error && (
            <div className="error" role="alert">
              {uiMessage(error)}
            </div>
          )}
          {query.trim() ? (
            matches.length ? (
              matches.map((item) => (
                <ToolLink
                  key={item.id}
                  title={ui(item.title)}
                  description={item.terms
                    .map(ui)
                    .filter((text) =>
                      words.some((w) => text.toLowerCase().includes(w)),
                    )
                    .join(" · ")}
                  onClick={() => select(item.id)}
                />
              ))
            ) : (
              <p role="status">{ui("找不到符合的設定，請嘗試其他關鍵字。")}</p>
            )
          ) : (
            fields
          )}
        </div>
      </div>
    </Modal>
  );
}
