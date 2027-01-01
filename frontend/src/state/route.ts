// Where the app is, as a query string, and the rules for moving between
// places in it. Pure and free of React so the rules can be tested on their
// own (frontend/tests); hooks/useRoute.ts is the part that touches history.
import type { Flaw, Good, Need, Price, WindowDays } from "../api/types";
import { HOME } from "./city.ts";
import { FLAWS, filtersFromQuery, isWindow, type Filters } from "./filters.ts";
import { isMineView, isOwnList, type MineView } from "../lib/mine.ts";

/** The rankings. Each is one axis; there is no combined score. talked is a
 *  count over a period (/api/ledger) and the rest are rating boards
 *  (/api/boards), the last five of them one rated thing each. */
export type SortId = "loved" | "popular" | "talked" | "gems" | "taste" | "value" | "service" | "atmosphere" | "wait";

/** What the city's panel holds besides a ranking: a page of its own that no
 *  sort or filter belongs to. */
export type PageId = "" | "ask" | "collections" | "analytics";

/** The profile's pages. Its tabs have an order of their own (Profile.tsx). */
export const PROFILE_PAGES = ["account", "visited", "wishlist", "preferences", "settings", "about"] as const;
export type ProfilePage = (typeof PROFILE_PAGES)[number];

export interface Route {
  /** home is the bare address, which opens the reader's home city
   *  (lib/settings.ts opened) while there is no landing page; city is the map;
   *  profile is the signed-in reader's own page, which belongs to no city. */
  screen: "home" | "city" | "profile";
  /** Which of the profile's pages. It means nothing on another screen. */
  profile: ProfilePage;
  /** The city's subreddit. On the home screen it is New York, which nothing
   *  shows; on the profile it is the city the reader came from, which the
   *  side bar still names and goes back to. */
  city: string;
  page: PageId;
  sort: SortId;
  /** The period the counts cover; null is the sort's own (SORTS[].window). */
  window: WindowDays | null;
  topic: string;
  /** A typed search (/api/search). While there is one the panel lists its
   *  answer in place of the ranking, which the sort and filters belong to. */
  q: string;
  /** The opening question of an Ask conversation (components/ask). Like q
   *  it takes the ranking's place, and the two never stand together: asking
   *  leaves the search and searching leaves the question. Only the opening
   *  question is in the link; the follow-ups live in the page
   *  (hooks/useAsk.ts). */
  ask: string;
  /** The open collection's id, on the collections page; "" is all of them.
   *  Its restaurants are of one city, which is the route's while it is open. */
  collection: string;
  cuisine: string;
  borough: string;
  /** A neighborhood. It and the borough are one choice: either ends the other. */
  hood: string;
  price: Price | "";
  /** Only places open at this moment. */
  openNow: boolean;
  goods: Good[];
  needs: Need[];
  flaws: Flaw[];
  /** What a signed-in reader's own places do to the list (lib/mine.ts):
   *  nothing, leave out where they have been, or be the list themselves.
   *  It means nothing for a reader who is not signed in, and is ignored. */
  mine: MineView;
  /** The open restaurant's key. */
  place: string | null;
  /** ?dev=1 shows the per-comment extraction link. */
  dev: boolean;
}

export const SORT_IDS: SortId[] = ["talked", "loved", "popular", "gems", "taste", "value", "service", "atmosphere", "wait"];
export const DEFAULT_SORT: SortId = "talked";

/** Whether the ledger answers this sort, and so whether a topic or a
 *  complaint can filter it. The rating boards take a cuisine, an area and
 *  what a place is good for. */
export const isLedgerSort = (s: SortId) => s === "talked";

export const HOME_ROUTE: Route = {
  screen: "home", profile: "account", city: HOME, page: "", sort: DEFAULT_SORT, window: null, topic: "", q: "", ask: "", collection: "", cuisine: "", borough: "", hood: "",
  price: "", openNow: false, goods: [], needs: [], flaws: [], mine: "", place: null, dev: false,
};

// Links from the old interface: ?category= named a ledger list and
// ?view=boards&board= a rating board. A link to Trending, which is gone,
// names no list and opens the city on its usual one, over that list's usual
// period: the week in the link was Trending's.
const namesTrending = (p: URLSearchParams) => p.get("sort") === "trending" || p.get("category") === "trending";

function legacySort(p: URLSearchParams): SortId | null {
  if (p.get("view") === "boards") return p.get("board") === "gems" ? "gems" : "loved";
  const c = p.get("category");
  return c === "top" ? "talked" : c === "gems" ? "gems" : null;
}

// Any of these in a link means a city is open. A bare URL is the landing page.
const CITY_PARAMS = ["subreddit", "r", "page", "sort", "topic", "q", "ask", "collection", "cuisine", "borough", "hood", "price", "open", "good", "need", "flaw", "window", "category", "view", "mine"];

// A link's ?mine=. One of the reader's own lists, a search and a question
// all take the ranking's place, so a link naming a list and either of the
// others opens the other.
function own(named: string | null, q: string): MineView {
  if (!isMineView(named)) return "";
  return q && isOwnList(named) ? "" : named;
}

export function parseRoute(search: string): Route {
  const p = new URLSearchParams(search);
  const dev = p.get("dev") === "1";
  if (p.has("profile")) {
    // ?profile=1 is the page's first address, from when it had one page.
    const named = p.get("profile") as ProfilePage;
    return { ...HOME_ROUTE, screen: "profile", profile: PROFILE_PAGES.includes(named) ? named : "account", city: p.get("subreddit")?.trim() || HOME, dev };
  }
  if (!CITY_PARAMS.some((k) => p.has(k))) return { ...HOME_ROUTE, dev };
  const f = filtersFromQuery(search, null);
  const named = p.get("sort");
  // Only a sort the link names outright can outrank its filters (settle).
  const asked = SORT_IDS.includes(named as SortId) ? (named as SortId) : legacySort(p);
  const win = Number(p.get("window"));
  const ask = (p.get("ask") ?? "").trim();
  const collection = ask ? "" : (p.get("collection") ?? "").trim();
  const q = ask || collection ? "" : (p.get("q") ?? "").trim();
  // Ask had a page of its own once, with nothing asked on it: that link opens the list.
  // So did Trending, which is gone, and its link does the same.
  const opens = p.get("page");
  const page: PageId = ask ? "ask" : collection ? "collections" : !q && (opens === "collections" || opens === "analytics") ? opens : "";
  const hood = (p.get("hood") ?? "").trim();
  return settle({
    screen: "city",
    profile: "account",
    city: p.get("subreddit")?.trim() || HOME,
    page,
    sort: asked ?? DEFAULT_SORT,
    window: isWindow(win) && !namesTrending(p) ? win : null,
    topic: f.topic.trim(),
    // A link naming both is the question's: the two never stand together.
    q,
    ask,
    collection,
    cuisine: f.cuisine,
    borough: hood ? "" : f.borough,
    hood,
    price: f.price,
    openNow: f.openNow,
    goods: f.goods,
    needs: f.needs,
    flaws: f.flaws,
    mine: own(p.get("mine"), q || page),
    place: p.get("r") || null,
    dev,
  }, asked);
}

/** The query string for a route, "" for the bare landing page. A city always
 *  names its subreddit, New York included, because that is what tells a city
 *  link from the landing page. */
export function formatRoute(r: Route): string {
  const p = new URLSearchParams();
  if (r.screen === "profile") {
    p.set("profile", r.profile === "account" ? "1" : r.profile);
    if (r.city !== HOME) p.set("subreddit", r.city);
  }
  if (r.screen === "city") {
    p.set("subreddit", r.city);
    // A question and a collection say which page they are on by themselves.
    if (r.page && !r.ask && !r.collection) p.set("page", r.page);
    if (r.sort !== DEFAULT_SORT) p.set("sort", r.sort);
    if (r.window != null) p.set("window", String(r.window));
    if (r.topic) p.set("topic", r.topic);
    if (r.q) p.set("q", r.q);
    if (r.ask) p.set("ask", r.ask);
    if (r.collection) p.set("collection", r.collection);
    if (r.cuisine) p.set("cuisine", r.cuisine);
    if (r.borough) p.set("borough", r.borough);
    if (r.hood) p.set("hood", r.hood);
    if (r.price) p.set("price", r.price);
    if (r.openNow) p.set("open", "1");
    r.goods.forEach((n) => p.append("good", n));
    r.needs.forEach((n) => p.append("need", n));
    r.flaws.forEach((n) => p.append("flaw", n));
    if (r.mine) p.set("mine", r.mine);
    if (r.place) p.set("r", r.place);
  }
  if (r.dev) p.set("dev", "1");
  const qs = p.toString();
  return qs ? `?${qs}` : "";
}

const LEDGER_ONLY = (r: Route) => r.topic !== "" || r.flaws.length > 0;

// A sort and its filters have to agree, because the rating boards cannot
// filter by topic or complaint. `keep` is the side the person
// just chose: picking a board drops the filters it cannot apply, and
// anything else moves a board to the list that can.
function settle(r: Route, keep: SortId | null): Route {
  if (isLedgerSort(r.sort) || !LEDGER_ONLY(r)) return r;
  if (keep != null && !isLedgerSort(keep)) return { ...r, topic: "", flaws: [] };
  return { ...r, sort: "talked" };
}

const RANKING_KEYS = ["sort", "window", "topic", "cuisine", "borough", "hood", "price", "openNow", "goods", "needs", "flaws"] as const;

/** The route after a change. Changing city starts that city clean: a
 *  cuisine, an area or a key from one city names nothing in another. An
 *  aspect cannot be both wanted and complained of (the API refuses the
 *  pair), so the one just ticked wins. */
export function applyPatch(r: Route, patch: Partial<Route>): Route {
  // Going to the page goes to all of them; naming one goes to the page.
  if (patch.collection) patch = { ...patch, page: "collections" };
  else if (patch.page !== undefined) patch = { ...patch, collection: "" };
  if (patch.screen === "home") return { ...HOME_ROUTE, dev: r.dev };
  if (patch.screen === "profile") return { ...HOME_ROUTE, dev: r.dev, screen: "profile", profile: patch.profile ?? "account", city: r.city };
  const arrives = r.screen !== "city" && (patch.screen === "city" || r.screen === "home");
  if ((patch.city != null && patch.city !== r.city) || arrives) {
    return settle({ ...HOME_ROUTE, dev: r.dev, city: r.city, ...patch, page: patch.ask ? "ask" : patch.page ?? "", screen: "city", profile: "account" }, patch.sort ?? null);
  }
  let next: Route = { ...r, ...patch, screen: "city", profile: "account" };
  if (patch.needs) next = { ...next, flaws: next.flaws.filter((x) => !(patch.needs as string[]).includes(x)) };
  else if (patch.flaws) next = { ...next, needs: next.needs.filter((x) => !(patch.flaws as string[]).includes(x)) };
  if (patch.hood) next = { ...next, borough: "" };
  else if (patch.borough) next = { ...next, hood: "" };
  next = { ...next, topic: next.topic.trim(), q: next.q.trim(), ask: next.ask.trim() };
  // A sort or a filter is asked of the ranking, so choosing one leaves the
  // search and the question. Opening and closing a restaurant does not.
  if (patch.q === undefined && patch.ask === undefined && RANKING_KEYS.some((k) => patch[k] !== undefined)) {
    next = { ...next, q: "", ask: "", page: "" };
  }
  // Ask takes the list's place as well. Opening it leaves the search, and a
  // search, a question's end or a list of the reader's own leaves the page.
  if (patch.page !== undefined && next.page) next = { ...next, q: "", ask: next.page === "ask" ? next.ask : "" };
  else if (patch.page === "" && patch.ask === undefined) next = { ...next, ask: "" };
  if (patch.q) next = { ...next, page: "" };
  // A search and a question take the same place in the panel: the one just
  // made replaces the other.
  if (next.ask && patch.ask) next = { ...next, q: "", page: "ask" };
  else if (next.q && patch.q) next = { ...next, ask: "" };
  // The reader's own list stands where the ranking, a search or a question
  // would, so each ends the others: opening the list leaves a search and a
  // question, and a search, a question, a sort or a filter leaves the list.
  // Leaving out where they have been is a filter on the ranking, and
  // outlasts all of them.
  // An answer needs its question: without one there is only the ranking.
  if (next.page === "ask" && !next.ask) next = { ...next, page: "" };
  if (patch.mine !== undefined && isOwnList(next.mine)) next = { ...next, q: "", ask: "", page: "" };
  else if (isOwnList(next.mine) && (next.q !== "" || next.page !== "" || RANKING_KEYS.some((k) => patch[k] !== undefined))) next = { ...next, mine: "" };
  // A collection needs its page, which each of those has now left.
  if (next.page !== "collections") next = { ...next, collection: "" };
  // A new sort has its own usual period, not the one chosen for the last.
  if (patch.sort != null && patch.sort !== r.sort && patch.window === undefined) next = { ...next, window: null };
  return settle(next, patch.sort ?? null);
}

export const toggle = <T,>(xs: T[], x: T): T[] => (xs.includes(x) ? xs.filter((y) => y !== x) : [...xs, x]);

export const filterCount = (r: Route) =>
  (r.topic ? 1 : 0) + (r.cuisine ? 1 : 0) + (r.borough || r.hood ? 1 : 0) + (r.price ? 1 : 0) + (r.openNow ? 1 : 0) + r.goods.length + r.needs.length + r.flaws.length;

/** The ledger's own filter object for a ledger sort over `window`. */
export function ledgerFilters(r: Route, window: WindowDays): Filters {
  return {
    algo: "v1", topic: r.topic, category: "top", window,
    cuisine: r.cuisine, borough: r.borough, hood: r.hood, price: r.price, openNow: r.openNow, goods: r.goods, needs: r.needs, flaws: r.flaws,
  };
}

export const flawLabel = (k: Flaw) => FLAWS.find((n) => n.k === k)?.label ?? k;
