import { ExportFields } from "./ExportFields";
import {desktop} from "./desktop";
import {translationVariant} from "./TranslationSettings";
import {t as ui, countLabel, uiMessage} from "./i18n";
import { useEffect, useState } from "react";
import { api } from "./api";
import type { Track, TranscriptVersion, TranslationVersion } from "./types";
import { Modal } from "./Modal";
import { resultStamp } from "./resultInfo";
import { loadExportPreferences, saveExportPreferences } from "./exportPreferences";
type Sources = {
    versions: TranscriptVersion[];
    translations: TranslationVersion[];
};
type CacheCleanup = { bytes: number; errors: {track_id: string; error: string}[] };
type Delivery = {
    cache_cleanup?: CacheCleanup | null;
    id: string | null;
    files: string[];
    has_zip: boolean;
    downloads: {index:number; name:string; path:string}[];
    tracks: {
        track_id: string;
        name?: string;
        files: string[];
        error: string | null;
        open_index?: number;
        written: string[];
        write_errors: {path:string; error:string}[];
    }[];
};
export function ExportDialog({ base, tracks, current, models, onClose }: {
    base: string;
    tracks: Track[];
    current: string;
    models: Record<string, string>;
    onClose: () => void;
}) {
    const [options, setOptions] = useState(loadExportPreferences);
    const {languages, formats, chinese, languageTag, destination, overwrite, clearCache} = options;
    const [ids, setIds] = useState([current]);
    const [saved, setSaved] = useState(false);
    const [sources, setSources] = useState<Record<string, Sources>>({}), [selection, setSelection] = useState<Record<string, {
        version: string;
        result_id: string | null;
    }>>({});
    const [loading, setLoading] = useState(true), [busy, setBusy] = useState(false), [error, setError] = useState(""), [delivery, setDelivery] = useState<Delivery | null>(null);
    useEffect(() => {
        const controller = new AbortController();
        void Promise.all(tracks.map(async (t) => {
            const [versions, translations] = await Promise.all([api<TranscriptVersion[]>(`${base}/tracks/${t.id}/versions`, "GET", undefined, { signal: controller.signal }), api<TranslationVersion[]>(`${base}/tracks/${t.id}/translations`, "GET", undefined, { signal: controller.signal })]);
            return [t.id, { versions, translations }] as const;
        })).then(rows => { if (controller.signal.aborted)
            return; setSources(Object.fromEntries(rows)); setSelection(Object.fromEntries(rows.map(([id, v]) => [id, { version: tracks.find(t => t.id === id)?.active_version || "", result_id: v.translations.find(t => t.active)?.id || null }]))); })
            .catch(e => { if (!controller.signal.aborted)
            setError(String(e)); }).finally(() => { if (!controller.signal.aborted)
            setLoading(false); });
        return () => controller.abort();
    }, [base]);
    async function chooseVersion(id: string, version: string) {
        setBusy(true);
        setError("");
        setDelivery(null);
        try {
            const translations = await api<TranslationVersion[]>(`${base}/tracks/${id}/translations?version=${encodeURIComponent(version)}`);
            setSources(v => ({ ...v, [id]: { ...v[id], translations } }));
            setSelection(v => ({ ...v, [id]: { version, result_id: translations.find(t => t.active)?.id || translations[0]?.id || null } }));
        }
        catch (e) {
            setError(String(e));
        }
        finally {
            setBusy(false);
        }
    }
    async function saveDefaults() {
        setError("");
        setSaved(false);
        try {
            await saveExportPreferences(options);
            setSaved(true);
        } catch (error) {
            setError(String(error));
        }
    }
    const eligible = tracks.filter(t => sources[t.id]?.versions.length);
    const selected = ids.filter(id => eligible.some(t => t.id === id));
    const hasChinese = selected.some(id => sources[id]?.translations.some(v => v.id === selection[id]?.result_id && v.target_language !== "en"));
    const toggle = (items: string[], value: string) => items.includes(value) ? items.filter(v => v !== value) : [...items, value];
    async function submit() {
        setBusy(true);
        setError("");
        setDelivery(null);
        try {
            setDelivery(await api<Delivery>(base + "/deliveries", "POST", { selections: selected.map(track_id => ({ track_id, ...selection[track_id]  })), languages:languages.map(l => l === "zh" ? "translated" : l), formats, chinese,
                language_tag: languageTag, destination, clear_cache: clearCache, overwrite: destination !== "download" && overwrite }, { timeoutMs: 120000 }));
        }
        catch (e) {
            setError(String(e));
        }
        finally {
            setBusy(false);
        }
    }
    async function cleanCache() {
        if (!delivery?.id) return;
        setBusy(true);
        setError("");
        try {
            const cleanup = await api<CacheCleanup>(base + "/deliveries/" + delivery.id + "/clear-cache", "POST");
            setDelivery({...delivery, cache_cleanup: cleanup});
        } catch (e) {
            setError(String(e));
        } finally {
            setBusy(false);
        }
    }
    return <Modal title={ui("字幕與逐字稿匯出")} onClose={onClose} busy={busy} className="export-dialog">
    <div className="batch-tools"><button disabled={busy || loading} onClick={() => { setIds(eligible.map(t => t.id)); setDelivery(null); }}>{ui("全選可匯出音軌")}</button><button disabled={busy} onClick={() => { setIds([]); setDelivery(null); }}>{ui("取消全選")}</button><span>{ui("已選 ")}{countLabel(selected.length, "tracks")}</span></div>
    <div className="batch-tracks">{tracks.map(t => <div className="batch-track" key={t.id}>
      <label className="check"><input type="checkbox" disabled={busy || loading || !sources[t.id]?.versions.length} checked={selected.includes(t.id)} onChange={() => { setIds(toggle(ids, t.id)); setDelivery(null); }}/><span>{t.name}</span></label>
      {selected.includes(t.id) && <div className="export-sources"><label>{ui("日文來源")}<select aria-label={ui("日文來源")} value={selection[t.id]?.version || ""} disabled={busy} onChange={e => void chooseVersion(t.id, e.target.value)}>{sources[t.id]?.versions.map(v => <option key={v.version} value={v.version}>{models[v.model || ""] || ui("匯入")}{v.extra_alignment ? ui(" + 對齊") : ""} · {resultStamp(v.created_at, v.created_at_estimated)}</option>)}</select></label>
        <label>{ui("譯文來源")}<select aria-label={ui("譯文來源")} value={selection[t.id]?.result_id || ""} disabled={busy} onChange={e => { setSelection({ ...selection, [t.id]: { ...selection[t.id], result_id: e.target.value || null } }); setDelivery(null); }}><option value="">{ui("無譯文")}</option>{sources[t.id]?.translations.map(v => <option key={v.id} value={v.id}>{models[v.model] || v.model} · {translationVariant(v)} · {resultStamp(v.created_at)}</option>)}</select></label></div>}
    </div>)}</div>
    <ExportFields value={options} busy={busy} hasChinese={hasChinese} onChange={next => {
      setOptions(next); setSaved(false); setDelivery(null);
    }} destinationPreview={<div className="export-destinations">{tracks.filter(t => selected.includes(t.id)).map(t => <p key={t.id} className="code">{t.source.slice(0,Math.max(t.source.lastIndexOf("/"), t.source.lastIndexOf("\\"))+1)}{destination === "sub" ? "sub/" : ""}</p>)}</div>} />
    <div className="batch-tools"><button type="button" disabled={busy || !languages.length || !formats.length} onClick={saveDefaults}>{ui("保存匯出設定為預設")}</button>{saved && <span role="status">{ui("已保存匯出預設")}</span>}</div>
    <small>{ui("下次匯出時沿用這些設定。")}</small>
    {error && <p className="error" role="alert">{uiMessage(error)}</p>}
    <button className="primary" disabled={busy || loading || !selected.length || !languages.length || !formats.length} onClick={() => void submit()}>{busy ? ui("準備匯出…") : ui("匯出")}</button>
    {delivery && <div className="delivery-result" role="status"><p>{ui("已產生 ")}{countLabel(delivery.files.length, "files")}</p>
      {delivery.tracks.map(t => <div key={t.track_id}><p>{t.name || t.track_id}：{countLabel(t.files.length, "files")}{t.error && <span className="error"> · {uiMessage(t.error)}</span>}</p>
        {t.written.map(path => <p key={path} className="code">{ui("已寫入：")}{path}</p>)}
        {desktop && delivery.id && t.open_index !== undefined && <button onClick={async () => {
          try { await api(base + "/deliveries/" + delivery.id + "/open/" + t.open_index, "POST"); }
          catch (e) { setError(String(e)); }
        }}>{ui("開啟輸出資料夾")}</button>}
        {t.write_errors.map(item => <p key={item.path} className="error">{item.path} · {ui(item.error)}</p>)}
      </div>)}
      {delivery.id && (!delivery.cache_cleanup || delivery.cache_cleanup.errors.length > 0) && <button type="button" disabled={busy} onClick={() => void cleanCache()}>{ui("清理已匯出音軌的轉錄快取")}</button>}
      {delivery.cache_cleanup && <div><p>{ui("已清理轉錄快取")} · {(delivery.cache_cleanup.bytes / 1048576).toFixed(1)} MiB</p>{delivery.cache_cleanup.errors.map(item => <p className="error" key={item.track_id}>{tracks.find(t => t.id === item.track_id)?.name} · {ui(item.error)}</p>)}</div>}
      {delivery.id && <div className="file-list">{delivery.downloads.map(file => <a key={file.index} href={`/api${base}/deliveries/${delivery.id}/files/${file.index}`} download>{file.path}</a>)}</div>}
      {delivery.id && delivery.has_zip && <a className="download-button" href={`/api${base}/deliveries/${delivery.id}`} download>{ui("下載 ZIP（含匯出報告）")}</a>}
    </div>}
  </Modal>;
}
