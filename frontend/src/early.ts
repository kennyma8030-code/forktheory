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
  // Where the places are is as much as all the rest asked for here, and of no
  // use before the map. On a slow line (index.html has the same rule for the
  // map's files) the app asks for it beside the map's own code instead, and
  // the list is there half a second sooner.
  const net = (navigator as Navigator & { connection?: { saveData?: boolean; effectiveType?: string; downlink?: number } }).connection;
  const slow = !!net && (!!net.saveData || (!!net.effectiveType && net.effectiveType !== "4g") || (net.downlink ?? 10) < 3);
  for (const path of firstReads(opened(parseRoute(window.location.search), loadSettings(store)))) {
    if (slow && /\/pins\b/.test(path)) continue;
    early.set(path, look(BASE + path, { headers: { Accept: "application/json" } }));
  }
} catch {
  // Only a head start. The app asks for everything itself.
}
