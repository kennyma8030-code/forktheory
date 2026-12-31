// What a reader has set on the profile's preferences and settings, apart from the theme
// (lib/theme.ts). Kept in the browser's storage, like the theme: it is about
// how this browser opens the site, and the tables that hold a reader's places
// have no column for it. Pure apart from the storage it is handed, so it can
// be tested (frontend/tests).
import { HOME } from "../state/city.ts";
import type { Good, Need, Price } from "../api/types";
import { GOODS, NEEDS, PRICES } from "../state/filters.ts";
import { DEFAULT_SORT, HOME_ROUTE, SORT_IDS, applyPatch, type Route, type SortId } from "../state/route.ts";
import { isOwnList } from "./mine.ts";
import type { ThemeStore } from "./theme";

/** Nothing but the restaurants; the search, the ranking's name and the
 *  cuisines; or those and the filters. */
export type Above = 0 | 1 | 2;

export interface Settings {
  /** The city the site opens on. */
  homeCity: string;
  /** The ranking a city opens on. */
  sort: SortId;
  /** The filters a city opens with, each a bubble that can be put out there. */
  price: Price | "";
  needs: Need[];
  goods: Good[];
  /** Whether a city opens without the places the reader has been to. */
  hideVisited: boolean;
  /** Whether a pin the reader has rated says their rating. */
  myRatingsOnMap: boolean;
  /** Whether snow falls behind the page (components/snow). */
  snow: boolean;
  /** How much stands over the restaurants on a phone (components/city/ListPane.tsx). */
  above: Above;
}

export const SETTINGS_KEY = "settings";
export const DEFAULT_SETTINGS: Settings = { homeCity: HOME, sort: DEFAULT_SORT, price: "", needs: [], goods: [], hideVisited: false, myRatingsOnMap: false, snow: true, above: 1 };

/** Those of `known` that `kept` names, in the order they are shown. */
const among = <T,>(known: { k: T }[], kept: unknown): T[] => (Array.isArray(kept) ? known.flatMap(({ k }) => (kept.includes(k) ? [k] : [])) : []);

/** The settings kept in `store`. Anything missing or not of its kind is the
 *  default, one setting at a time, and so is all of it where the store
 *  cannot be read or holds something else. */
export function loadSettings(store: ThemeStore | null | undefined): Settings {
  try {
    const kept: unknown = JSON.parse(store?.getItem(SETTINGS_KEY) ?? "null");
    if (!kept || typeof kept !== "object") return DEFAULT_SETTINGS;
    const k = kept as Record<string, unknown>;
    return {
      homeCity: typeof k.homeCity === "string" && k.homeCity ? k.homeCity : DEFAULT_SETTINGS.homeCity,
      // Every setting is kept together, so "loved" beside no word of the snow
      // is only the default of the days before both, and not a choice.
      sort: k.sort === "loved" && k.snow === undefined ? DEFAULT_SETTINGS.sort : SORT_IDS.includes(k.sort as SortId) ? (k.sort as SortId) : DEFAULT_SETTINGS.sort,
      price: PRICES.find((p) => p === k.price) ?? "",
      needs: among(NEEDS, k.needs),
      goods: among(GOODS, k.goods),
      hideVisited: k.hideVisited === true,
      myRatingsOnMap: k.myRatingsOnMap === true,
      // On until it is switched off, which settings kept before it was there never did.
      snow: k.snow !== false,
      above: ([0, 1, 2] as const).find((n) => n === k.above) ?? DEFAULT_SETTINGS.above,
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
}

export function saveSettings(store: ThemeStore | null | undefined, settings: Settings): void {
  try {
    store?.setItem(SETTINGS_KEY, JSON.stringify(settings));
  } catch {
    // Storage that refuses a write is not worth an error the reader would see.
  }
}

/** What the settings add to a move into a city. Only arriving takes them: a
 *  link says what it says, and a sort or a filter chosen inside a city is the
 *  reader's for that visit. Leaving out where they have been means something only to
 *  someone signed in. */
export function arrival(settings: Settings, signedIn: boolean): Partial<Route> {
  const { sort, price, needs, goods } = settings;
  return { sort, ...(price && { price }), ...(needs.length && { needs }), ...(goods.length && { goods }), ...(signedIn && settings.hideVisited ? { mine: "hide" as const } : {}) };
}

/** A route as it is shown. There is no landing page for now, so the bare
 *  address is the reader's home city, opened as their settings say. Whether
 *  they are signed in is not known this early, and leaving out where they
 *  have been means nothing until they are. */
export const opened = (r: Route, settings: Settings): Route =>
  r.screen === "home" ? { ...HOME_ROUTE, dev: r.dev, screen: "city", city: settings.homeCity, ...arrival(settings, true) } : r;

/** Whether a move enters a city: from another screen, or from another city. */
export const enters = (from: Route, patch: Partial<Route>): boolean =>
  from.screen === "city" ? patch.city != null && patch.city !== from.city : patch.city != null || patch.screen === "city";

/** A move into a city, opened as the settings say wherever the move does not
 *  say itself. One that only leaves the reader's own list says nothing. */
export function arriving(patch: Partial<Route>, settings: Settings, signedIn: boolean): Partial<Route> {
  const set = arrival(settings, signedIn);
  return { ...set, ...patch, mine: patch.mine || set.mine || "" };
}

/** Whether the ranked list is what the city shows, which is where the switch
 *  that leaves out visited places is. */
export const onRanking = (r: Route): boolean => r.screen === "city" && !r.q && !r.page && !isOwnList(r.mine);

/** A move inside a city, with visited places left out again where it comes
 *  back to the ranking and they were when it was left: the reader's own lists
 *  take that choice's place in the route while they are open. */
export function returning(from: Route, patch: Partial<Route>, hiding: boolean): Partial<Route> {
  if (!hiding || from.screen !== "city" || onRanking(from)) return patch;
  const next = applyPatch(from, patch);
  return next.city === from.city && onRanking(next) ? { ...patch, mine: "hide" } : patch;
}
