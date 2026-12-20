import type {
  Account, BoardId, CategoryVoice, BoardResponse, City, CommentSort, Extraction, Facets, Feed, LedgerItem, LedgerResponse, Me, Mention, MyPlace, MyPlaceIn, NameRow, Page, PinRow, RatingCategory, RestaurantDetail, SearchMatched, SearchResponse, SearchVocabulary, Voice, WindowDays,
} from "./types";
import type { Filters } from "../state/filters";
import { HOME, currentCity, withCity } from "../state/city";
import { Departure, clearTrip, isSignInRefusal, sendToSignIn, SIGN_IN_NEEDED, SIGN_IN_STUCK } from "../lib/signin";

const BASE: string = import.meta.env.VITE_API_BASE ?? "";

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

// FastAPI reports failures as {detail} (a string, or a list of validation
// errors) and this API's database handler as {error, detail}.
async function readDetail(res: Response): Promise<string> {
  try {
    const body = await res.json();
    const d = body?.detail ?? body?.error;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((x: { msg?: string }) => x.msg ?? "").filter(Boolean).join("; ");
  } catch {
    /* not JSON */
  }
  return `${res.status} ${res.statusText}`.trim();
}

// One trip to the sign-in route between the several requests a screen makes
// at once, and the way back from it (lib/signin.ts, Departure).
const trip = new Departure();
/** Whether that trip is under way, for the loading screen to stay up for. */
export const signInTrip = { subscribe: trip.subscribe, leaving: () => trip.leaving };
// Long enough for a slow navigation to replace the page, after which
// nothing here runs; short enough that one which never happens is not a
// screen that loads forever.
const LEAVE_MS = 20_000;
const tripStore = (): Storage | null => {
  try {
    return window.sessionStorage;
  } catch {
    return null; // blocked; sendToSignIn copes without it
  }
};
// Back from a trip that signed nobody in: the next refusal may start another.
const cameBack = () => {
  clearTrip(tripStore());
  trip.back(new ApiError(SIGN_IN_NEEDED, 401));
};

// A page restored from the back/forward cache is this same page, timers
// frozen and requests still waiting, shown again after the visitor backed
// out of Google. Failing those requests also empties them from the memo
// below, which never keeps a failure.
if (typeof window !== "undefined") {
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) cameBack();
  });
}

/** The site is closed to an allow-list and this visitor's session is gone.
 *  Leaves for the sign-in route and waits, so the screen keeps its loading
 *  state instead of flashing an error on the way out; fails at once if
 *  signing in was just tried and did not hold. */
async function signIn(body: unknown): Promise<never> {
  if (!trip.leaving) {
    const going = sendToSignIn(body, {
      now: Date.now(), here: window.location, store: tripStore(), go: (url) => window.location.assign(url),
    });
    if (!going) throw new ApiError(SIGN_IN_STUCK, 401);
    trip.leave(LEAVE_MS, new ApiError(SIGN_IN_NEEDED, 401));
  }
  return trip.wait();
}

// Every read is one city's, so the city goes on here, once, and no caller
// can forget it (state/city.ts). The landing page reads several cities at
// once and names each one.
async function get<T>(path: string, signal?: AbortSignal, city: string = currentCity()): Promise<T> {
  const res = await fetch(BASE + withCity(path, city), { signal, headers: { Accept: "application/json" } });
  if (res.status === 401) {
    const body: unknown = await res.clone().json().catch(() => null);
    if (isSignInRefusal(res.status, body)) return signIn(body);
  }
  if (!res.ok) throw new ApiError(await readDetail(res), res.status);
  return (await res.json()) as T;
}

// A change to what the reader keeps (/api/me). Never memoized and never
// shared: it is one person's, and the answer is the state it left.
async function send<T>(method: "PUT" | "DELETE", path: string, body?: unknown, city: string = currentCity()): Promise<T | null> {
  const res = await fetch(BASE + withCity(path, city), {
    method, headers: { Accept: "application/json", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 401) {
    const refusal: unknown = await res.clone().json().catch(() => null);
    if (isSignInRefusal(res.status, refusal)) return signIn(refusal);
  }
  if (!res.ok) throw new ApiError(await readDetail(res), res.status);
  return res.status === 204 ? null : ((await res.json()) as T);
}

export function ledgerParams(f: Filters, limit = 50, offset = 0): string {
  const p = new URLSearchParams({
    algo: f.algo, category: f.category, window: String(f.window), limit: String(limit),
  });
  if (offset) p.set("offset", String(offset));
  if (f.topic) p.set("topic", f.topic);
  if (f.cuisine) p.set("cuisine", f.cuisine);
  if (f.borough) p.set("borough", f.borough);
  f.needs.forEach((n) => p.append("need", n));
  f.flaws.forEach((n) => p.append("flaw", n));
  return p.toString();
}

// The rating views are built by the worker; until they exist the API says 503.
const REBUILDING = "Ratings are being rebuilt. Try again in a minute.";
const calmly = <T,>(p: Promise<T>) =>
  p.catch((e: unknown) => {
    throw e instanceof ApiError && e.status === 503 ? new ApiError(REBUILDING, 503) : e;
  });

const key = (k: string) => encodeURIComponent(k);

// Short-lived memo for per-restaurant reads. The scoring views only change
// when the worker refreshes them (~30 min), so reopening a restaurant, or
// opening one that search already prefetched on highlight, costs nothing.
// The request is NOT tied to any caller's AbortSignal: it is shared, and
// useFetch already discards results for a caller that has moved on.
const TTL = 5 * 60_000;
// A shared first page of a ranking lives only this long. The list's later
// pages are fetched fresh as the reader scrolls, so an old first page would
// sit above newer ones in one list; a minute is how long the server itself
// keeps a ranking (app/rankcache.py), so this serves nothing it would not.
const PAGE_TTL = 60_000;
interface Entry {
  at: number;
  ttl: number;
  value: Promise<unknown>;
  /** Set once the request has answered, so a reader can take it without waiting a tick. */
  settled?: { value: unknown };
}
const memo = new Map<string, Entry>();

function cached<T>(what: string, load: () => Promise<T>, city: string = currentCity(), ttl = TTL): Promise<T> {
  // A key names a place only within its city.
  const id = `${city}|${what}`;
  const hit = memo.get(id);
  if (hit && Date.now() - hit.at < hit.ttl) return hit.value as Promise<T>;
  const value = load();
  const entry: Entry = { at: Date.now(), ttl, value };
  memo.set(id, entry);
  value.then(
    (v) => void (entry.settled = { value: v }),
    () => void (memo.get(id) === entry && memo.delete(id)), // never cache a failure
  );
  return value;
}

// ---- A city's first page of ranking, shared ----
// The landing page reads each city's default ranking ahead of the visitor
// (hooks/usePrefetch.ts), and the city view's first page asks for the same
// thing, so both go through the memo under the request's own path. The
// request is never tied to a caller's AbortSignal: the route changing aborts
// the city view's call, and that must neither cancel what the prefetcher
// started nor fail the entry for the next reader. Each caller instead stops
// waiting for it when its own signal fires. Only for a first page with no
// filters: every other ranking read stays as it was.

const aborted = () => new DOMException("Aborted", "AbortError");

function until<T>(p: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return p;
  return new Promise<T>((resolve, reject) => {
    if (signal.aborted) return reject(aborted());
    const stop = () => reject(aborted());
    signal.addEventListener("abort", stop, { once: true });
    p.then(
      (v) => { signal.removeEventListener("abort", stop); resolve(v); },
      (e: unknown) => { signal.removeEventListener("abort", stop); reject(e); },
    );
  });
}

const pageId = (path: string) => `page|${path}`;

/** The answer to a shared first page if it is already here, else undefined. */
export function peekPage<T>(path: string, city: string = currentCity()): T | undefined {
  const e = memo.get(`${city}|${pageId(path)}`);
  return e?.settled && Date.now() - e.at < e.ttl ? (e.settled.value as T) : undefined;
}

/** Drops a shared first page, so the next ask for it goes to the API (a retry). */
export function forgetPage(path: string, city: string = currentCity()): void {
  memo.delete(`${city}|${pageId(path)}`);
}

/** `bbox` is the map's area the list is kept to (lib/zone.ts boxParam), or
 *  empty for the whole city. Last, so the paths without one are as they were. */
export const ledgerPath = (f: Filters, limit = 50, offset = 0, bbox = "") =>
  `/api/ledger?${ledgerParams(f, limit, offset)}${bbox ? `&bbox=${encodeURIComponent(bbox)}` : ""}`;

export function boardsPath(
  board: BoardId, window: WindowDays, cuisine: string, borough: string, limit = 50, offset = 0, bbox = "",
): string {
  const p = new URLSearchParams({ board, window: String(window), limit: String(limit) });
  if (offset) p.set("offset", String(offset));
  if (cuisine) p.set("cuisine", cuisine);
  if (borough) p.set("borough", borough);
  if (bbox) p.set("bbox", bbox);
  return `/api/boards?${p}`;
}

export const api = {
  /** `share` is for an unfiltered first page only; see "A city's first page of ranking, shared".
   *  `bbox` keeps the list to an area of the map (ledgerPath). */
  ledger: (f: Filters, signal?: AbortSignal, limit = 50, city?: string, offset = 0, share = false, bbox = "") => {
    const path = ledgerPath(f, limit, offset, bbox);
    if (!share) return get<LedgerResponse>(path, signal, city);
    const c = city ?? currentCity();
    return until(cached(pageId(path), () => get<LedgerResponse>(path, undefined, c), c, PAGE_TTL), signal);
  },
  /** Restaurants ranked by the rating. The window only sets the counts beside each row. */
  boards: (
    board: BoardId, window: WindowDays, cuisine: string, borough: string, signal?: AbortSignal, limit = 50, city?: string,
    offset = 0, share = false, bbox = "",
  ) => {
    const path = boardsPath(board, window, cuisine, borough, limit, offset, bbox);
    if (!share) return calmly(get<BoardResponse>(path, signal, city));
    const c = city ?? currentCity();
    return until(cached(pageId(path), () => calmly(get<BoardResponse>(path, undefined, c)), c, PAGE_TTL), signal);
  },
  /** Where the first places of a ledger list are, for the map: the list
   *  under the same filters, far past the page the panel has read. */
  ledgerPins: (f: Filters, signal?: AbortSignal, bbox = "") => {
    const p = new URLSearchParams(ledgerParams(f));
    p.delete("limit");
    // Kept to the map area the list is, numbered within it (ledgerPath).
    if (bbox) p.set("bbox", bbox);
    // A 503 here is the API's "busy, try again" (a ranking it waited too
    // long for), said as calmly as the boards' (useRanking asks again).
    return calmly(get<PinRow[]>(`/api/ledger/pins?${p}`, signal));
  },
  /** The same for a rating board. */
  boardPins: (board: BoardId, cuisine: string, borough: string, signal?: AbortSignal, bbox = "") => {
    const p = new URLSearchParams({ board });
    if (cuisine) p.set("cuisine", cuisine);
    if (borough) p.set("borough", borough);
    if (bbox) p.set("bbox", bbox);
    return calmly(get<PinRow[]>(`/api/boards/pins?${p}`, signal));
  },
  /** A city's best-liked few, for the card beside its name on the landing
   *  page. Rated places only: the card prints a percentage for each, and the
   *  board also holds places with too few opinions for one, which can come
   *  first. Its total is then the number of rated places too. */
  cityTop: (city: string) =>
    cached("top3", () => calmly(get<BoardResponse>("/api/boards?board=top&rated=true&window=30&limit=3", undefined, city)), city),
  /** The comments behind one count of a rating. */
  voices: (
    entityKey: string, voice: Voice | CategoryVoice, category: RatingCategory | null, sort: CommentSort, offset: number,
    limit = 50, signal?: AbortSignal,
  ) =>
    calmly(get<Page<Mention>>(
      `/api/restaurants/${key(entityKey)}/voices?voice=${voice}&sort=${sort}&limit=${limit}&offset=${offset}` +
        (category ? `&category=${category}` : ""),
      signal,
    )),
  /** One restaurant as a ledger row for this window, ranked or not. */
  ledgerEntity: (entityKey: string, window: WindowDays, topic = "") =>
    cached(`le|${entityKey}|${window}|${topic}`, () =>
      get<LedgerItem>(
        `/api/ledger/entity?key=${key(entityKey)}&window=${window}` +
          (topic ? `&topic=${encodeURIComponent(topic)}` : ""),
      )),
  /** Every searchable name of one city, as compact rows; see lib/search.ts.
   *  `v` is the row format: /api/names is browser-cached for 5 minutes, so a
   *  format change must change the URL or a stale copy is parsed as the new shape. */
  names: (city: string) => cached("names", () => get<NameRow[]>("/api/names?v=2", undefined, city), city),
  /** The words search knows without a model; see lib/terms.ts. */
  searchVocabulary: (city: string) =>
    cached("vocab", () => get<SearchVocabulary>("/api/search/vocabulary", undefined, city), city),
  /** Places for a typed query. fast never waits on a model; full may, the
   *  first time anyone asks that query. */
  search: (q: string, mode: "fast" | "full", signal?: AbortSignal) =>
    get<SearchResponse>(`/api/search/query?q=${encodeURIComponent(q)}&mode=${mode}`, signal),
  /** The comments a search result counts beyond the ones it came with, by
   *  the mention ids it named (at most lib/results.ts COMMENTS_PAGE a call). */
  searchComments: (ids: number[], signal?: AbortSignal) =>
    get<Mention[]>(`/api/search/comments?${ids.map((id) => `ids=${id}`).join("&")}`, signal),
  /** A text match's comments for one place past the ones it named by id:
   *  `limit` of them from position `offset`, in the answer's order. */
  searchMatched: (place: string, m: SearchMatched, offset: number, limit: number, signal?: AbortSignal) => {
    const p = new URLSearchParams({ key: place, need: String(m.need), offset: String(offset), limit: String(limit) });
    m.words.forEach((w) => p.append("words", w));
    return get<Mention[]>(`/api/search/matched?${p}`, signal);
  },
  facets: (signal?: AbortSignal) => get<Facets>("/api/facets", signal),
  /** The cities that have a board, New York first. */
  cities: (signal?: AbortSignal) => get<City[]>("/api/cities", signal),
  restaurant: (entityKey: string) =>
    cached(`r|${entityKey}`, () => get<RestaurantDetail>(`/api/restaurants/${key(entityKey)}`)),
  /** Recent, firsthand, strongly negative comments, most upvoted first. */
  standoutNegatives: (entityKey: string) =>
    cached(`neg|${entityKey}`, () =>
      get<Mention[]>(`/api/restaurants/${key(entityKey)}/standout-negatives?limit=5`)),
  /** What the extractor took from one comment (t1_) or post (t3_). Memoized per item.
   *  get() adds the page's city, which picks the thread prompt whose rows are shown. */
  extraction: (itemId: string) =>
    cached(`x|${itemId}`, () => get<Extraction>(`/api/extractions/${key(itemId)}`)),
  mentions: (entityKey: string, sort: CommentSort, offset: number, limit = 50, signal?: AbortSignal) =>
    get<Page<Mention>>(
      `/api/restaurants/${key(entityKey)}/mentions?sort=${sort}&limit=${limit}&offset=${offset}`,
      signal,
    ),
  /** Who is signed in, and whether the site has sign-in at all. */
  me: (signal?: AbortSignal) => get<Me>("/api/me", signal, HOME),
  account: (signal?: AbortSignal) => get<Account>("/api/me/account", signal, HOME),
  /** The places the reader keeps in one city; empty for nobody. Never memoized. */
  myPlaces: (city: string, signal?: AbortSignal) => get<MyPlace[]>("/api/me/places", signal, city),
  keepPlace: (city: string, entityKey: string, body: MyPlaceIn) =>
    send<MyPlace>("PUT", `/api/me/places/${key(entityKey)}`, body, city) as Promise<MyPlace>,
  unkeepPlace: (city: string, entityKey: string) => send<null>("DELETE", `/api/me/places/${key(entityKey)}`, undefined, city),
  /** Deletes the account and everything kept for it, and signs out. */
  forgetMe: () => send<null>("DELETE", "/api/me", undefined, HOME),
  /** One city's posts and comments, newest first. Not memoized: it is live. */
  feed: (o: { q?: string; placesOnly?: boolean; limit?: number }, signal?: AbortSignal, city?: string) => {
    const p = new URLSearchParams({ limit: String(o.limit ?? 30) });
    if (o.q) p.set("q", o.q);
    if (o.placesOnly) p.set("places_only", "true");
    return get<Feed>(`/api/feed?${p}`, signal, city);
  },
};
