// The first requests, sent from the page itself (index.html) while the bundle
// is still on its way. Every request costs a trip across the country, and the
// bundle would only start these once its own trip was over. Built into the
// page by vite.config.ts, so it stays small and takes nothing from the app
// but the rules for what the app will ask (lib/paths.ts firstReads).
import { look } from "./lib/keep";
import { firstReads } from "./lib/paths";
import { loadSettings, opened } from "./lib/settings";
import { parseRoute } from "./state/route";

const BASE: string = import.meta.env.VITE_API_BASE ?? "";

try {
  let store: Storage | null = null;
  try {
    store = window.localStorage;
  } catch {
    /* blocked: the settings are the usual ones */
  }
  const early = (window.__early = new Map());
  for (const path of firstReads(opened(parseRoute(window.location.search), loadSettings(store)))) {
    early.set(path, look(BASE + path, { headers: { Accept: "application/json" } }));
  }
} catch {
  // Only a head start. The app asks for everything itself.
}
