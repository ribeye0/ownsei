import { readPreference, writePreference } from "./interfacePreferences";
import simplified from "./locales/zh-Hans.json";
import english from "./locales/en.json";
export type Locale = "zh-Hant" | "zh-Hans" | "en";
export type LocalePreference = Locale | "auto";

// Browsers expose language preferences, not the OS language directly. Explicit
// script tags take precedence over regions. Respect the first supported language.
export function systemLocale(languages: readonly string[]): Locale {
  for (const language of languages) {
    const parts = language.toLowerCase().replace(/_/g, "-").split("-");
    if (parts[0] === "en") return "en";
    if (parts[0] !== "zh") continue;
    if (parts.includes("hant") || parts.includes("cht")) return "zh-Hant";
    if (parts.includes("hans") || parts.includes("chs")) return "zh-Hans";
    return parts.some(part => ["tw", "hk", "mo"].includes(part)) ? "zh-Hant" : "zh-Hans";
  }
  return "en";
}
export function localePreference(): LocalePreference {
  const value = readPreference("ownsei:locale");
  return value === "zh-Hans" || value === "zh-Hant" || value === "en" ? value : "auto";
}
export function locale(): Locale {
  const preference = localePreference();
  if (preference !== "auto") return preference;
  return systemLocale(typeof navigator === "undefined" ? [] : navigator.languages?.length ? navigator.languages : [navigator.language]);
}
// Only application-owned strings pass through this lookup. Audio names, notes,
// editable prompt text, transcripts and raw logs are never converted as UI labels.
export function t(text: string): string {
  const language = locale();
  const dictionary: Record<string, string> | undefined = language === "en" ? english : language === "zh-Hans" ? simplified : undefined;
  return dictionary && Object.hasOwn(dictionary, text) ? dictionary[text] : text;
}
export function localeTag(language: Locale = locale()) {
  return language === "en" ? "en" : language === "zh-Hans" ? "zh-CN" : "zh-TW";
}
export function languageName(language: string) {
  return language === "en" ? t("英文") : language === "zh-Hans" ? t("簡體中文") : t("繁體中文");
}
export function setLocale(value: LocalePreference) {
  writePreference("ownsei:locale", value);
  document.documentElement.lang = localeTag(locale());
  window.dispatchEvent(new Event("ownsei:preferences"));
}

// Old workspaces store progress as text. Match complete application messages;
// captured filenames and model IDs are always substituted verbatim.
const statusTemplates = [
  "處理程序提前結束（結束碼 {0}），請查看任務日誌",
  "模型準備程序提前結束（結束碼 {0}），請查看詳細紀錄。",
  "無法啟動 Windows 檔案選擇器：{0}。也可直接輸入路徑。",
  "無法開啟 Windows 檔案選擇器（結束碼 {0}），也可直接輸入路徑。",
  "無法開啟 Windows 檔案選擇器（結束碼 {0}），也可直接輸入路徑。\n{1}",
  "磁碟空間不足：{0} 所在磁碟只剩 {1}，此次準備預估至少需要 {2} GiB 可用空間。請清理空間後重試；已下載的檔案會保留供續傳。",
  "磁碟空間不足：{0} 所在磁碟只剩 {1}。請清理空間後重試；已下載的檔案會保留供續傳。",
  "已處理 {0}/{1} 句（每批最多 {2} 句）", "已處理 {0}/{1} 句；{2} 句翻譯失敗",
  "沿用已完成 {0}/{1} 句", "翻譯完成：{0} 秒，{1} 句／分鐘；重試 {2} 次，拆批 {3} 次，隔離 {4} 句，回退 {5} 次",
  "翻譯完成：{0} 秒", "完成 {0}/{1} 條音軌；失敗 {2} 條，可恢復未完成項目", "完成 {0}/{1} 條音軌",
  "Haas / speech.cpp 日文轉錄：{0}/{1} 片段", "FireRedVAD：{0}/{1} 秒（CPU）",
  "{0} VAD 切分台詞（CPU）", "台詞篩選：保留 {0}/{1} 句，排除 {2} 句；詳見 {3}",
  "{0}: 保留已完成的 {1} 階段", "{0}: {1} 完成", "Q5_K_M 已處理 {0}/{1} 句",
  "載入 {0} 翻譯模型", "載入 {0} 模型", "載入 {0}", "校驗 {0}",
  "人物譯名整理 {0}/{1} 句；目前 {2} 人", "人物譯名記憶：{0} 人；{1} 個區段，{2} 個未完成",
  "整理人物譯名（{0}；最多 {1} 個區段；後續重用快取）", "沿用本次翻譯的人物譯名檢查點：{0} 人",
  "請求逾時：{0}。介面已解除等待，可重新載入；操作是否已完成請以目前結果為準。",
  "術語日文重複：{0}", "已生成 {0}/{1} tokens",
  "模型輸出異常重複（第 {0} 句，同一片段連續重複 {1} 字元）",
  "模型輸出異常重複（同一片段連續重複 {0} 字元）", "翻譯推理服務回傳錯誤（HTTP {0}）",
].map(template => ({
  template,
  pattern: new RegExp("^" + template.split(/\{\d+\}/).map(part =>
    part.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&")).join("(.+?)") + "$", "s"),
}));

export function uiMessage(text: string): string {
  if (text.startsWith("Error: ")) return uiMessage(text.slice(7));
  const translated = t(text);
  if (translated !== text || locale() === "zh-Hant") return translated;
  const diagnostic = /^第 (\d+(?:–\d+)?) 句：(.+)$/.exec(text);
  if (diagnostic) {
    const [, range, detail] = diagnostic;
    const prefix = t(range.includes("–") ? "第 {0}–{1} 句：" : "第 {0} 句：");
    const ends = range.split("–");
    return prefix.replace(/\{(\d+)\}/g, (_, index) => ends[Number(index)])
      + detail.split("；").map(uiMessage).join(locale() === "en" ? "; " : "；");
  }
  for (const {template, pattern} of statusTemplates) {
    const args = pattern.exec(text);
    if (args) return t(template).replace(/\{(\d+)\}/g, (_, index) => args[Number(index) + 1]);
  }
  return text;
}

export function countLabel(value: number, unit: "tracks" | "cues" | "jobs" | "files"): string {
  if (locale() === "en") {
    const noun = unit === "jobs" ? "active job" : unit.slice(0, -1);
    return value + " " + noun + (value === 1 ? "" : "s");
  }
  return value + t({tracks:" 條音軌", cues:" 句", jobs:" 個活動任務", files:" 個檔案"}[unit]);
}
