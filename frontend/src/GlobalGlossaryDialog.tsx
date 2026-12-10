import {useEffect, useState} from "react";
import {api} from "./api";
import {Modal} from "./Modal";
import {GlossaryEditor} from "./GlossaryEditor";
import {readEntries, type TermEntry, type TermLanguage} from "./terminology";
import {t as ui, uiMessage} from "./i18n";
export function GlobalGlossaryDialog({defaults, initialField, onClose}: {defaults: TermEntry[]; initialField: TermLanguage; onClose: () => void}) {
    const [field, setField] = useState<TermLanguage>(initialField);
    const [values, setValues] = useState({zh:"[]", en:"[]"}), [revision, setRevision] = useState(0);
    const [loaded, setLoaded] = useState(false), [busy, setBusy] = useState(true), [error, setError] = useState("");
    async function load(signal?: AbortSignal) {
        setBusy(true);setError("");
        try {
            const result = await api<{revision:number; glossary_entries:TermEntry[]; glossary_entries_en?:TermEntry[]}>("/preferences/global", "GET", undefined, {signal});
            if (!signal?.aborted) {setValues({zh:JSON.stringify(result.glossary_entries,null,2), en:JSON.stringify(result.glossary_entries_en || [],null,2)});setRevision(result.revision);setLoaded(true);}
        } catch(e) {if (!signal?.aborted) setError(String(e));}
        finally {if (!signal?.aborted) setBusy(false);}
    }
    useEffect(() => {
        const controller = new AbortController(); void load(controller.signal);
        return () => controller.abort();
    }, []);
    async function save() {
        setBusy(true);setError("");
        try {const entries=readEntries(values.zh), english=readEntries(values.en,true,"en"); await api("/preferences/global", "PUT", {revision, glossary_entries:entries, glossary_entries_en:english}); onClose();}
        catch(e) {setError(String(e));} finally {setBusy(false);}
    }
    return <Modal title={ui("全局術語表")} onClose={onClose} busy={busy} className="glossary-dialog">
      {loaded ? <GlossaryEditor field={field} onLanguage={setField} value={values[field]} onChange={value => setValues({...values,[field]:value})} scope="global" disabled={busy}/> : <p>{busy ? ui("讀取設定中…") : ui("尚未載入設定")}</p>}
      <p>{ui("儲存後只用於新提交的翻譯任務；正在執行及續跑的任務、既有譯文不受影響。專案同名術語優先。")}</p>
      {error && <p className="error" role="alert">{uiMessage(error)}</p>}
      <div className="manager-actions">
        <button disabled={busy} onClick={() => void load()}>{loaded ? ui("重新載入（捨棄此草稿）") : ui("重新載入")}</button>
        <button disabled={busy || !loaded} onClick={() => setValues({...values,[field]:JSON.stringify(field === "en" ? [] : defaults,null,2)})}>{ui("載入預設術語至草稿")}</button>
        <button disabled={busy} onClick={onClose}>{ui("取消")}</button>
        <button className="primary" disabled={busy || !loaded} onClick={() => void save()}>{ui("儲存全局術語")}</button>
      </div>
    </Modal>;
}
