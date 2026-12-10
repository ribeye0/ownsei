import {api} from "./api";

declare global {
  interface Window { ownseiDesktop?: boolean }
}
export const desktop = window.ownseiDesktop === true;

// Browser storage belongs to an origin. The desktop backend can change its
// loopback port, so keep its navigation state with the workspace instead.
let values: Record<string, string> = {};
let writing = Promise.resolve();
export async function loadNavigation() {
  if (desktop) values = await api<Record<string, string>>("/desktop/navigation");
}
export function navigationValue(key: string): string | null {
  return desktop ? values[key] ?? null : localStorage.getItem(key);
}
export function saveNavigation(key: string, value: string | null) {
  if (!desktop) {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
    return;
  }
  if ((values[key] ?? null) === value) return;
  if (value === null) delete values[key];
  else values[key] = value;
  writing = writing.then(() => api("/desktop/navigation", "POST", {key, value}, {keepalive:true})).then(() => {}, e => {
    window.dispatchEvent(new CustomEvent("ownsei:settings-error", {detail:String(e)}));
  });
}
