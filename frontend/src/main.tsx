import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ApiError } from "./api";
import { loadNavigation } from "./desktop";
import { loadInterfacePreferences, recoverInterfacePreferences } from "./interfacePreferences";
import { localeTag, t as ui, uiMessage } from "./i18n";
import "./style.css";

function StartupError({error}: {error: unknown}) {
  const [working, setWorking] = useState(false);
  const [failure, setFailure] = useState("");
  const detail = error instanceof ApiError ? error.detail : null;
  const path = detail && typeof detail === "object" && "code" in detail &&
    detail.code === "invalid_interface_preferences" && "path" in detail && typeof detail.path === "string" ? detail.path : null;
  async function recover() {
    setWorking(true);
    try {
      await recoverInterfacePreferences();
      location.reload();
    } catch (e) {
      setFailure(uiMessage(String(e)));
      setWorking(false);
    }
  }
  return <main><h1>Ownsei</h1>
    {path ? <><p role="alert">{ui("無法讀取介面設定檔。")} <code>{path}</code></p>
      <p>{ui("可修正檔案後重新載入，或備份目前檔案並恢復預設介面設定。")}</p>
      <button disabled={working} onClick={recover}>{ui("備份並恢復預設設定")}</button></> :
      <p role="alert">{uiMessage(String(error))}</p>}
    <button disabled={working} onClick={() => location.reload()}>{ui("重新載入")}</button>
    {failure && <p role="alert">{failure}</p>}
  </main>;
}

const root = createRoot(document.getElementById("root")!);
Promise.all([loadInterfacePreferences(), loadNavigation()]).then(() => root.render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)).catch(error => {
  document.documentElement.lang = localeTag();
  root.render(<StartupError error={error} />);
});
