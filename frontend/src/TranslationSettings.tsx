import {t as ui} from "./i18n";
export const qformerLabels = {
  "hant-a": "舊 A",
  "hant-600": "舊版",
  "hant-v2-350": "v2",
  "hans-300": "舊版",
  "hans-v2-579": "v2",
} as const;
export type QFormer = keyof typeof qformerLabels;
export type TranslationOptions = {context: number; names: boolean; history: boolean; qformer?: QFormer};
export function qformersFor(target: string): QFormer[] {
  if (target === "en") return [];
  return target === "zh-Hans" ? ["hans-v2-579", "hans-300"] : ["hant-v2-350", "hant-a", "hant-600"];
}
export function optionsForTarget(options: TranslationOptions, model: string, target: string, installed: readonly string[]): TranslationOptions {
  const {qformer, ...common} = options;
  if (target === "en") return {...common, names: false};
  if (model !== speechTranslation) return common;
  const choices = qformersFor(target);
  const available = choices.filter(choice => installed.includes(choice));
  return {...common, qformer: qformer && available.includes(qformer) ? qformer : available[0] ?? choices[0]};
}
export function translationVariant(version: {model: string; target_language?: string; translation_options?: {qformer?: QFormer}}) {
  if (version.model === speechTranslation && version.translation_options?.qformer) {
    const choice = version.translation_options.qformer;
    const language = choice.startsWith("hans-") ? ui("簡體中文") : ui("繁體中文");
    return `${language} · ${ui(qformerLabels[choice])}`;
  }
  if (version.target_language === "en") return ui("英文");
  return version.target_language === "zh-Hans" ? ui("簡體") : ui("繁體");
}
export const contextSizes = [8192,16384,32768,65536,98304,131072,262144];
export const speechTranslation = "ownsei-s2tt-nailong-9b-a-q5-k-m";
export const defaultTranslation = "index-nativelong-9b-q5-k-m";
export function translationDefaults(model: string): TranslationOptions {
  if (model === speechTranslation) return {context:262144,names:true,history:false};
  return (model === "index-nativelong-9b-q5-k-m" || model === "index-nativelong-9b") ? {context:65536,names:false,history:true} : {context:8192,names:true,history:false};
}
export function directOptions(current: TranslationOptions, installed: string[], target: string): TranslationOptions {
  const {qformer} = optionsForTarget(current, speechTranslation, target, installed);
  return {...translationDefaults(speechTranslation), qformer, names:false};
}
export function TranslationSettings({value,onChange,disabled=false,audioOnly=false,english=false}: {
  value:TranslationOptions;onChange:(value:TranslationOptions)=>void;disabled?:boolean;audioOnly?:boolean;english?:boolean;
}) {
  return <details className="translation-experiments native-long-settings"><summary>{ui("翻譯處理設定")}</summary>
    <label>{ui("上下文容量")}<select aria-label={ui("翻譯上下文容量")} value={value.context} disabled={disabled}
      onChange={e=>onChange({...value,context:Number(e.target.value)})}>
      {contextSizes.map(size=><option key={size} value={size}>{size/1024}K</option>)}
    </select></label>
    <label className="check"><input type="checkbox" checked={value.history} disabled={disabled}
      onChange={e=>onChange({...value,history:e.target.checked})}/>{ui("參照前批已完成的譯文")}</label>
    {!audioOnly && !english && <label className="check"><input type="checkbox" checked={value.names} disabled={disabled}
      onChange={e=>onChange({...value,names:e.target.checked})}/>{ui("套用共享人物譯名記憶")}</label>}
    {!audioOnly && !english && <small>{ui("輸入與輸出共用上下文容量；容量不足時縮減參照或拆批。人工術語優先於自動人物譯名。")}</small>}
  </details>;
}
