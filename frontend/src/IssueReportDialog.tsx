import { useEffect, useState } from "react";
import { api } from "./api";
import { t as ui } from "./i18n";
import { issueReport } from "./resultInfo";
import type { Cue } from "./types";

export type ReportContext = Parameters<typeof issueReport>[0] & { cue?: Cue };

export function IssueReportDialog({context, onClose}: {context: ReportContext; onClose: () => void}) {
  const [code, setCode] = useState("");
  const [full, setFull] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const reportText = issueReport(context, {full:false, code});
  const reportFull = context.cue ? full : issueReport(context);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const { location, cue } = context;
    void api<{code:string}>("/locations/compact", "POST", location, {signal})
      .then(result => { if (!signal.aborted) setCode(result.code); })
      .catch(() => {}); // The original location is always available.
    if (cue) {
      const query = new URLSearchParams({revision: String(cue.revision)});
      if (location.translation) query.set("translation", location.translation);
      void api<Cue["provenance"]>(`/projects/${location.project}/cues/${encodeURIComponent(cue.id)}/diagnostics?${query}`, "GET", undefined, {signal})
        .then(provenance => { if (!signal.aborted) setFull(issueReport({...context, cue:{...cue, provenance}})); })
        .catch(e => { if (!signal.aborted) setError(e instanceof Error ? ui(e.message) : String(e)); });
    }
    return () => controller.abort();
  }, [context]);
  async function copy(text: string) {
    try { await navigator.clipboard.writeText(text); setCopied(true); }
    catch { setCopied(false); }
  }
  return (
    <div className="modal-backdrop">
      <section
        className="modal issue-report"
        role="dialog"
        aria-modal="true"
        aria-label={ui("問題定位資訊")}
      >
        <h2>{ui("回報問題")}</h2>
        <p>
          {ui(
            "複製這份資訊並附在問題回報中，再補充實際遇到的問題。已包含專案、音軌、目前的轉錄與翻譯版本與句段定位；不會自動傳送。",
          )}
        </p>
        <textarea
          aria-label={ui("問題定位內容")}
          readOnly
          value={reportText}
          onFocus={(e) => e.currentTarget.select()}
        />
        <div className="manager-actions">
          <button onClick={onClose}>{ui("關閉")}</button>
          <button disabled={!reportFull}
            onClick={() => void copy(reportFull)}
          >
            {ui("複製完整診斷")}
          </button>
          <button
            onClick={() => void copy(reportText)}
          >
            {ui("複製定位資訊")}
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
        <small role="status">
          {copied
            ? ui("已複製，可直接貼上回報")
            : ui("若無法複製，可點選上方內容後按 Ctrl+C")}
        </small>
      </section>
    </div>
  );
}
