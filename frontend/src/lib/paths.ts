// The API's addresses for what a city's view reads. Apart from the client
// (api/client.ts) because the page asks for the first of them before the
// client has arrived (src/early.ts), and an answer is only found again under
// the very address it was asked for. Pure, so it can be tested without a
// browser (frontend/tests).
import type { BoardId, WindowDays } from "../api/types";
import type { Filters } from "../state/filters";
import { withCity } from "../state/city.ts";
import { ledgerFilters, type Route } from "../state/route.ts";
import { RANKING_PAGE } from "./paging.ts";
import { onRanking } from "./settings.ts";
import { sortOf } from "./sorts.ts";

/** What every list takes alike, a rating board or the ledger. */
function narrowTo(p: URLSearchParams, f: Pick<Filters, "price" | "openNow" | "goods">): void {
  if (f.price) p.set("price", f.price);
  if (f.openNow) p.set("open_now", "true");
  f.goods.forEach((n) => p.append("good", n));
}

export function ledgerParams(f: Filters, limit = 50, offset = 0): string {
  const p = new URLSearchParams({
    algo: f.algo, category: f.category, window: String(f.window), limit: String(limit),
  });
  if (offset) p.set("offset", String(offset));
  if (f.topic) p.set("topic", f.topic);
  if (f.cuisine) p.set("cuisine", f.cuisine);
  if (f.borough) p.set("borough", f.borough);
  if (f.hood) p.set("hood", f.hood);
  narrowTo(p, f);
  f.needs.forEach((n) => p.append("need", n));
  f.flaws.forEach((n) => p.append("flaw", n));
  return p.toString();
}

/** `bbox` is the map's area the list is kept to (lib/zone.ts boxParam), or
 *  empty for the whole city. Last, so the paths without one are as they were. */
export const ledgerPath = (f: Filters, limit = 50, offset = 0, bbox = "") =>
  `/api/ledger?${ledgerParams(f, limit, offset)}${bbox ? `&bbox=${encodeURIComponent(bbox)}` : ""}`;

/** What a rating board can be narrowed by. */
export type BoardFilters = Pick<Filters, "cuisine" | "borough" | "hood" | "price" | "openNow" | "goods" | "needs">;
export const NO_BOARD_FILTERS: BoardFilters = { cuisine: "", borough: "", hood: "", price: "", openNow: false, goods: [], needs: [] };

function narrow(p: URLSearchParams, f: BoardFilters): void {
  if (f.cuisine) p.set("cuisine", f.cuisine);
  if (f.borough) p.set("borough", f.borough);
  if (f.hood) p.set("hood", f.hood);
  narrowTo(p, f);
  f.needs.forEach((n) => p.append("need", n));
}

export function boardsPath(board: BoardId, window: WindowDays, f: BoardFilters, limit = 50, offset = 0, bbox = ""): string {
  const p = new URLSearchParams({ board, window: String(window), limit: String(limit) });
  if (offset) p.set("offset", String(offset));
  narrow(p, f);
  if (bbox) p.set("bbox", bbox);
  return `/api/boards?${p}`;
}

/** Where a ledger list's places are, for the map. */
export function ledgerPinsPath(f: Filters, bbox = ""): string {
  const p = new URLSearchParams(ledgerParams(f));
  p.delete("limit");
  // Kept to the map area the list is, numbered within it (ledgerPath).
  if (bbox) p.set("bbox", bbox);
  return `/api/ledger/pins?${p}`;
}

/** The same for a rating board. */
export function boardPinsPath(board: BoardId, f: BoardFilters, bbox = ""): string {
  const p = new URLSearchParams({ board });
  narrow(p, f);
  if (bbox) p.set("bbox", bbox);
  return `/api/boards/pins?${p}`;
}

const key = (k: string) => encodeURIComponent(k);

export const CITIES = "/api/cities";
export const ME = "/api/me";
export const ASK_STATUS = "/api/ask/status";
export const FACETS = "/api/facets?places=true";
export const HOODS = "/api/neighborhoods";
/** `v` is the row format: /api/names is kept by the browser, so a format
 *  change must change the URL or a stale copy is parsed as the new shape. */
export const NAMES = "/api/names?v=3";
export const restaurantPath = (entityKey: string) => `/api/restaurants/${key(entityKey)}?workings=false`;
export const similarPath = (entityKey: string) => `/api/restaurants/${key(entityKey)}/similar`;
export const ledgerEntityPath = (entityKey: string, window: WindowDays, topic = "") =>
  `/api/ledger/entity?key=${key(entityKey)}&window=${window}` + (topic ? `&topic=${encodeURIComponent(topic)}` : "");
export const searchPath = (q: string, mode: "fast" | "full") => `/api/search/query?q=${encodeURIComponent(q)}&mode=${mode}`;

/** Where `route`'s ranking is asked for: the path, which is also what the shared first page is kept under. */
export function rankingPath(route: Route, offset: number, bbox = ""): string {
  const sort = sortOf(route.sort);
  const window = route.window ?? sort.window;
  return sort.board
    ? boardsPath(sort.board, window, route, RANKING_PAGE, offset, bbox)
    : ledgerPath(ledgerFilters(route, window), RANKING_PAGE, offset, bbox);
}

/** And where its places are. */
export function rankingPinsPath(route: Route, bbox = ""): string {
  const sort = sortOf(route.sort);
  return sort.board ? boardPinsPath(sort.board, route, bbox) : ledgerPinsPath(ledgerFilters(route, route.window ?? sort.window), bbox);
}

/** What the page asks for as it opens on `route`, city and all, in the order
 *  it is wanted. One missing here is only asked for later, by whoever draws
 *  it; one that nobody then asks for is a request wasted. */
export function firstReads(route: Route): string[] {
  const { city } = route;
  const own: string[] = [];
  if (route.screen === "city") {
    if (onRanking(route)) own.push(rankingPath(route, 0), rankingPinsPath(route));
    if (route.q) own.push(searchPath(route.q, "fast"), NAMES);
    if (route.place) own.push(ledgerEntityPath(route.place, route.window ?? sortOf(route.sort).window), restaurantPath(route.place));
    own.push(FACETS, HOODS);
  }
  return [...own.map((p) => withCity(p, city)), CITIES, ME, ASK_STATUS];
}
