import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import type { Library } from "./ModelLibrary";

export type ModelJob = {status:string; stage:string; message:string; error:string|null; bytes_done:number; bytes_total:number; transfer_bytes_done?:number; files_done:number; files_total:number};
export type ManagedModel = {target_languages?:string[]; audio_only_available?:boolean; qformers?:string[]; id:string; name:string; role:string; parameters:string; format:string; basic:boolean; repo:string; revision:string; url:string; license_url:string; download_bytes_estimate:number; vram_estimate:string; installed:boolean; runtime_ready:boolean; ready:boolean; dependencies:string[]; bytes:number; source_bytes:number; job:ModelJob|null};

type Inventory = { models: ManagedModel[]; library: Library };
export type ModelCatalog = { models: ManagedModel[]; library: Library | null; error: string };

// The workspace needs availability at startup and when it regains focus. Download
// progress needs a live subscription only while a model-dependent dialog is open.
export function useModelCatalog(dialog: string) {
  const period = dialog === "models" ? 1500 : dialog === "process" || dialog === "batch" ? 5000 : 0;
  const [catalog, setCatalog] = useState<ModelCatalog>({ models: [], library: null, error: "" });
  const [generation, setGeneration] = useState(0);
  const refresh = useCallback(() => setGeneration(value => value + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let loading = false;
    const load = async () => {
      if (loading || controller.signal.aborted || document.hidden) return;
      clearTimeout(timer);
      loading = true;
      let retry = false;
      try {
        const data = await api<Inventory>("/models", "GET", undefined, { signal: controller.signal });
        if (!controller.signal.aborted) setCatalog({ ...data, error: "" });
      } catch (error) {
        retry = true;
        if (!controller.signal.aborted) setCatalog(previous => ({ ...previous, error: String(error) }));
      } finally {
        loading = false;
        if (!controller.signal.aborted && (period || retry))
          timer = setTimeout(load, period || 10000);
      }
    };
    void load();
    window.addEventListener("focus", load);
    document.addEventListener("visibilitychange", load);
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener("focus", load);
      document.removeEventListener("visibilitychange", load);
    };
  }, [period, generation]);
  return { catalog, refresh };
}
