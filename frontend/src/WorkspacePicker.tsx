import { useState } from "react";
import { api } from "./api";
import { t as ui, uiMessage } from "./i18n";

export function WorkspacePicker() {
  const [pending, setPending] = useState(false);
  const [path, setPath] = useState("");
  const [error, setError] = useState("");
  async function choose() {
    setPending(true);
    setError("");
    try {
      const result = await api<{ path: string | null }>(
        "/desktop/workspace",
        "POST",
        {},
        { timeoutMs: 310000 },
      );
      if (result.path) setPath(result.path);
    } catch (e) {
      setError(String(e));
    } finally {
      setPending(false);
    }
  }
  return (
    <div className="workspace-picker">
      <button type="button" disabled={pending} onClick={() => void choose()}>
        {ui("選用既有工作區")}
      </button>
      {path && (
        <p role="status">
          {ui("下次啟動使用的工作區：")}
          {path}
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {uiMessage(error)}
        </p>
      )}
    </div>
  );
}
