import type {
  Account, AskEvent, AskRequest, AskResponse, AskStatus, BoardId, BoardResponse, CategoryVoice, City, Collection, CollectionIn, CommentQuery, Extraction, Facets, Feed, HoodGroup, LedgerItem, LedgerResponse, Me, Mention, MyPlace, MyPlaceIn, NameRow, Page, PinRow, RatingCategory, RestaurantDetail, SearchMatched, SearchResponse, SearchVocabulary, SimilarPlace, SimilarSaid, Voice, WindowDays,
} from "./types";
import type { Filters } from "../state/filters";
import { HOME, currentCity, withCity } from "../state/city";
import { look, type Look } from "../lib/keep";
import {
  ASK_STATUS, CITIES, FACETS, HOODS, ME, NAMES, boardPinsPath, boardsPath, ledgerEntityPath, ledgerPath, ledgerPinsPath,
  restaurantPath, searchPath, similarPath, type BoardFilters,
} from "../lib/paths";
import { Departure, clearTrip, isSignInRefusal, sendToSignIn, SIGN_IN_NEEDED, SIGN_IN_STUCK } from "../lib/signin";
import { asEvent, sseSplit } from "../lib/ask";
import { patiently } from "../lib/patience";

const BASE: string = import.meta.env.VITE_API_BASE ?? "";

export class ApiError extends Error {
  /** `unreadable`: the status was fine but the body could not be read. */
  constructor(message: string, readonly status: number, readonly unreadable = false) {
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
// out of the trip. Failing those requests also empties them from the memo
// below, which never keeps a failure.
if (typeof window !== "undefined") {
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) cameBack();
  });
}

/** The site is closed by a password and this visitor's access is gone.
 *  Leaves for the password page and waits, so the screen keeps its loading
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

/** A successful status whose body is not the JSON it should be: a proxy's
 *  HTML page, or an answer cut off on the way. Not a network failure, and
 *  said differently (lib/ask.ts failureOf). */
export const UNREADABLE = "The server's answer could not be read.";

// Every request is one city's, so the city goes on here, once, and no
// caller can forget it (state/city.ts). The landing page reads several
// cities at once and names each one. Reads and Ask's one write share it:
// the same sign-in refusal and the same error shape. A read refused for a
// second or two is asked again (lib/patience.ts); a question to Ask is not,
// since its refusals are the reader's to know about.
async function request<T>(path: string, init: RequestInit, city: string): Promise<T> {
  const go = () => fetch(BASE + withCity(path, city), { ...init, headers: { Accept: "application/json", ...init.headers } });
  return answered<T>(init.method === "POST" ? await go() : await patiently(go, init.signal));
}

/** What a response says, or why it says nothing. */
async function answered<T>(res: Response): Promise<T> {
  if (res.status === 401) {
    const body: unknown = await res.clone().json().catch(() => null);
    if (isSignInRefusal(res.status, body)) return signIn(body);
  }
  if (!res.ok) throw new ApiError(await readDetail(res), res.status);
  try {
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError(UNREADABLE, res.status, true);
  }
}

// A change to what the reader keeps (/api/me). Never memoized and never
// shared: it is one person's, and the answer is the state it left.
async function send<T>(method: "PUT" | "DELETE", path: string, body?: unknown, city: string = currentCity()): Promise<T | null> {
  const said = body === undefined ? undefined : JSON.stringify(body);
  const res = await patiently(() => fetch(BASE + withCity(path, city), {
    method, headers: { Accept: "application/json", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: said,
    // Sent even if the page is left meanwhile, as far as browsers allow it.
    keepalive: !said || said.length < 20_000,
  }));
  if (res.status === 401) {
    const refusal: unknown = await res.clone().json().catch(() => null);
    if (isSignInRefusal(res.status, refusal)) return signIn(refusal);
  }
  if (!res.ok) throw new ApiError(await readDetail(res), res.status);
  return res.status === 204 ? null : ((await res.json()) as T);
}

const get = <T,>(path: string, signal?: AbortSignal, city: string = currentCity()) => request<T>(path, { signal }, city);

/** Is handed an answer from an earlier visit, to draw until the read it was
 *  given to resolves with today's. Not called where there is none. */
export type Show<T> = (kept: T) => void;

/** What the page asked for before this file had arrived (src/early.ts), once. */
function early(url: string): Look | undefined {
  const had = window.__early?.get(url);
  window.__early?.delete(url);
  return had;
}

/**
 * A read whose last answer is worth showing while it is asked again
 * (lib/keep.ts): the lists, a restaurant, the filters, the names. Where
 * nothing has changed since, it resolves to the very object `show` was
 * given, so that nothing is drawn twice.
 *
 * Not for what is one reader's own, nor for what is live.
 */
async function reread<T>(path: string, signal?: AbortSignal, city: string = currentCity(), show?: Show<T>): Promise<T> {
  const url = withCity(path, city);
  const init: RequestInit = { signal, headers: { Accept: "application/json" } };
  // The early one was sent under nobody's signal, so its caller only stops waiting for it.
  const looked = early(url) ?? look(BASE + url, init);
  const text = await until(looked.kept, signal);
  let kept: { value: T } | null = null;
  if (text !== null) {
    try {
      kept = { value: JSON.parse(text) as T };
      show?.(kept.value);
    } catch {
      /* cut off when it was stored: there is nothing to show */
    }
  }
  let first: Promise<Response> | null = until(looked.now, signal);
  const go = () => {
    const res = first ?? fetch(BASE + url, { ...init, cache: "no-cache" });
    first = null;
    return res;
  };
  try {
    const res = await patiently(go, signal);
    if (!res.ok || !kept) return await answered<T>(res);
    // The same bytes are the same answer.
    const now = await res.text();
    if (now === text) return kept.value;
    try {
      return JSON.parse(now) as T;
    } catch {
      throw new ApiError(UNREADABLE, res.status, true);
    }
  } catch (e) {
    // A server that is busy or out of reach does not take away what is on
    // screen. One that says the thing is not there does.
    const gone = e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 429;
    if (kept && !gone && !signal?.aborted) return kept.value;
    throw e;
  }
}

// This tab's name to the server, so a question asked again supersedes the
// one still running from here (app/routers/ask.py Running) without touching
// another tab's, or another reader's behind the same address.
const ASK_SESSION: string = (() => {
  try {
    return crypto.randomUUID();
  } catch {
    return Math.random().toString(36).slice(2) + Date.now().toString(36);
  }
})();

// The stand-in for /api/ask while there is no server to answer it
// (dev/askFixture.ts). Only a dev server started with VITE_ASK_FIXTURE set
// uses it: "1" with Ask switched on, "off" with it switched off. In a
// production build import.meta.env.DEV is false, the branch is dropped and
// the fixture's module is never bundled.
const FIXTURE: string = import.meta.env.DEV ? import.meta.env.VITE_ASK_FIXTURE ?? "" : "";
const ASK_FIXTURE = import.meta.env.DEV && (FIXTURE === "1" || FIXTURE === "off");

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
// sit above newer ones in one list. Asking again costs a trip and, where
// nothing has changed, no download (lib/keep.ts).
const PAGE_TTL = 60_000;
interface Entry {
  at: number;
  ttl: number;
  value: Promise<unknown>;
  /** Set once the request has answered, so a reader can take it without waiting a tick. */
  settled?: { value: unknown };
  /** The answer from an earlier visit, while the request is under way. */
  kept?: { value: unknown };
  /** Who else is waiting, to be handed that. */
  shows: Set<Show<never>>;
}
const memo = new Map<string, Entry>();

function cached<T>(
  what: string, load: (show: Show<T>) => Promise<T>, city: string = currentCity(), ttl = TTL, show?: Show<T>,
): Promise<T> {
  // A key names a place only within its city.
  const id = `${city}|${what}`;
  const hit = memo.get(id);
  if (hit && Date.now() - hit.at < hit.ttl) {
    if (show && !hit.settled) {
      if (hit.kept) show(hit.kept.value as T);
      else hit.shows.add(show as Show<never>);
    }
    return hit.value as Promise<T>;
  }
  const shows = new Set<Show<never>>(show ? [show as Show<never>] : []);
  const entry: Entry = { at: Date.now(), ttl, shows, value: Promise.resolve() };
  memo.set(id, entry);
  const value = load((kept) => {
    entry.kept = { value: kept };
    shows.forEach((s) => (s as Show<T>)(kept));
    shows.clear();
  });
  entry.value = value;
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

/** `show`, silent once its caller has stopped waiting. */
const heard = <T,>(show?: Show<T>, signal?: AbortSignal): Show<T> | undefined => show && ((kept) => void (signal?.aborted || show(kept)));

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

/** A comment list's ordering as query parameters. The order and the
 *  extraction are sent only when asked for, so a reader's request is the
 *  one it always was. */
const commentQuery = (q: CommentQuery) =>
  `sort=${q.sort}` + (q.order ? `&order=${q.order}` : "") + (q.extraction ? "&extraction=true" : "") +
  (q.q ? `&q=${encodeURIComponent(q.q)}` : "");

export const mentionsPath = (entityKey: string, q: CommentQuery, offset: number, limit: number) =>
  `/api/restaurants/${key(entityKey)}/mentions?${commentQuery(q)}&limit=${limit}&offset=${offset}`;

/**
 * Reads `paths` into the browser's cache, for a reader who looks about to ask
 * for them. Whoever does ask within the minute is answered from there
 * (lib/keep.ts), and one who asks sooner waits for this same request.
 */
export async function readAhead(paths: string[], city: string = currentCity()): Promise<void> {
  const init: RequestInit = { headers: { Accept: "application/json" }, priority: "low" };
  await Promise.all(paths.map((p) => look(BASE + withCity(p, city), init).now.then((r) => r.text()).catch(() => {})));
}

export const api = {
  /** `share` is for an unfiltered first page only; see "A city's first page of ranking, shared".
   *  `bbox` keeps the list to an area of the map (ledgerPath). */
  ledger: (f: Filters, signal?: AbortSignal, limit = 50, city?: string, offset = 0, share = false, bbox = "", show?: Show<LedgerResponse>) => {
    const path = ledgerPath(f, limit, offset, bbox);
    // A first page is worth showing from before. The ones after it are read under it, and have to match it.
    if (!share) return offset ? get<LedgerResponse>(path, signal, city) : reread<LedgerResponse>(path, signal, city, show);
    const c = city ?? currentCity();
    return until(cached<LedgerResponse>(pageId(path), (s) => reread(path, undefined, c, s), c, PAGE_TTL, heard(show, signal)), signal);
  },
  /** Restaurants ranked by the rating. The window only sets the counts beside each row. */
  boards: (
    board: BoardId, window: WindowDays, f: BoardFilters, signal?: AbortSignal, limit = 50, city?: string,
    offset = 0, share = false, bbox = "", show?: Show<BoardResponse>,
  ) => {
    const path = boardsPath(board, window, f, limit, offset, bbox);
    if (!share) return calmly(offset ? get<BoardResponse>(path, signal, city) : reread<BoardResponse>(path, signal, city, show));
    const c = city ?? currentCity();
    return until(cached<BoardResponse>(pageId(path), (s) => calmly(reread(path, undefined, c, s)), c, PAGE_TTL, heard(show, signal)), signal);
  },
  /** Where the first places of a ledger list are, for the map: the list
   *  under the same filters, far past the page the panel has read. */
  ledgerPins: (f: Filters, signal?: AbortSignal, bbox = "", show?: Show<PinRow[]>) =>
    // A 503 here is the API's "busy, try again" (a ranking it waited too
    // long for), said as calmly as the boards' (useRanking asks again).
    calmly(reread<PinRow[]>(ledgerPinsPath(f, bbox), signal, undefined, show)),
  /** The same for a rating board. */
  boardPins: (board: BoardId, f: BoardFilters, signal?: AbortSignal, bbox = "", show?: Show<PinRow[]>) =>
    calmly(reread<PinRow[]>(boardPinsPath(board, f, bbox), signal, undefined, show)),
  /** A city's best-liked few, for the card beside its name on the landing
   *  page. Rated places only: the card prints a percentage for each, and the
   *  board also holds places with too few opinions for one, which can come
   *  first. Its total is then the number of rated places too. */
  cityTop: (city: string) =>
    cached("top3", () => calmly(get<BoardResponse>("/api/boards?board=top&rated=true&window=30&limit=3", undefined, city)), city),
  /** The comments behind one count of a rating. */
  voices: (
    entityKey: string, voice: Voice | CategoryVoice, category: RatingCategory | null, q: CommentQuery, offset: number,
    limit = 50, signal?: AbortSignal,
  ) =>
    calmly(get<Page<Mention>>(
      `/api/restaurants/${key(entityKey)}/voices?voice=${voice}&${commentQuery(q)}&limit=${limit}&offset=${offset}` +
        (category ? `&category=${category}` : ""),
      signal,
    )),
  /** One restaurant as a ledger row for this window, ranked or not. */
  ledgerEntity: (entityKey: string, window: WindowDays, topic = "", show?: Show<LedgerItem>) =>
    cached<LedgerItem>(`le|${entityKey}|${window}|${topic}`, (s) =>
      reread(ledgerEntityPath(entityKey, window, topic), undefined, undefined, s), undefined, TTL, show),
  /** Every searchable name of one city, as compact rows; see lib/search.ts. */
  names: (city: string, show?: Show<NameRow[]>) => cached<NameRow[]>("names", (s) => reread(NAMES, undefined, city, s), city, TTL, show),
  /** The words search knows without a model; see lib/terms.ts. */
  searchVocabulary: (city: string, show?: Show<SearchVocabulary>) =>
    cached<SearchVocabulary>("vocab", (s) => reread("/api/search/vocabulary", undefined, city, s), city, TTL, show),
  /** Places for a typed query. fast never waits on a model; full may, the
   *  first time anyone asks that query. */
  search: (q: string, mode: "fast" | "full", signal?: AbortSignal, show?: Show<SearchResponse>) =>
    reread<SearchResponse>(searchPath(q, mode), signal, undefined, show),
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
  /** An answer to the last of `messages`, written from what people said in
   *  the city. Whole, not streamed, and several seconds coming: the caller
   *  shows the wait and can abort it with `signal`. `trace` (?dev=1) asks
   *  for the request's whole flow as well (AskResponse.trace). */
  ask: (req: AskRequest, signal?: AbortSignal, city?: string, trace = false): Promise<AskResponse> => {
    if (ASK_FIXTURE) return import("../dev/askFixture").then((f) => f.fakeAsk(req, signal, trace));
    return request<AskResponse>(trace ? "/api/ask?trace=true" : "/api/ask", {
      method: "POST", signal, body: JSON.stringify(req),
      headers: { "Content-Type": "application/json", "X-Ask-Session": ASK_SESSION },
    }, city ?? currentCity());
  },
  /** The same answer, with what happens on the way handed to `onEvent` as it
   *  happens (POST /api/ask?stream=true): the lookups, and the answer's words
   *  as they are written. What it resolves to is the checked answer, as
   *  `ask` gives it; a failure part way is thrown as the plain request's
   *  would be. An older server, which answers whole, is read whole, with no
   *  events. */
  askStream: async (req: AskRequest, onEvent: (e: AskEvent) => void, signal?: AbortSignal, city?: string, trace = false): Promise<AskResponse> => {
    if (ASK_FIXTURE) return import("../dev/askFixture").then((f) => f.fakeAsk(req, signal, trace, onEvent));
    const path = trace ? "/api/ask?stream=true&trace=true" : "/api/ask?stream=true";
    const res = await fetch(BASE + withCity(path, city ?? currentCity()), {
      method: "POST", signal, body: JSON.stringify(req),
      headers: { Accept: "text/event-stream, application/json", "Content-Type": "application/json", "X-Ask-Session": ASK_SESSION },
    });
    if (res.status === 401) {
      const body: unknown = await res.clone().json().catch(() => null);
      if (isSignInRefusal(res.status, body)) return signIn(body);
    }
    if (!res.ok) throw new ApiError(await readDetail(res), res.status);
    const aborted = (e: unknown) => e instanceof DOMException && e.name === "AbortError";
    if (!res.body || !(res.headers.get("content-type") ?? "").includes("text/event-stream")) {
      try {
        return (await res.json()) as AskResponse;
      } catch (e) {
        if (aborted(e)) throw e;
        throw new ApiError(UNREADABLE, res.status, true);
      }
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      let chunk: ReadableStreamReadResult<Uint8Array>;
      try {
        chunk = await reader.read();
      } catch (e) {
        if (aborted(e)) throw e;
        // The connection dropped part way: the network's failure, as fetch's own is.
        throw new TypeError("the answer's stream was cut off");
      }
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value, { stream: true });
      const { events, rest } = sseSplit(buffer);
      buffer = rest;
      for (const raw of events) {
        const e = raw as { type?: unknown; reply?: unknown; status?: unknown; detail?: unknown } | null;
        if (e?.type === "done") return e.reply as AskResponse;
        if (e?.type === "error") {
          throw new ApiError(typeof e.detail === "string" ? e.detail : "", typeof e.status === "number" ? e.status : 500);
        }
        const event = asEvent(raw);
        if (event) onEvent(event);
      }
    }
    // The stream ended without saying how: an answer cut off on the way.
    throw new ApiError(UNREADABLE, res.status, true);
  },
  /** Whether Ask is switched on: the switch, the offer and the asking are
   *  shown only when it says so. Asked once for the whole site. */
  askStatus: () => {
    if (ASK_FIXTURE) return import("../dev/askFixture").then((f) => f.fakeStatus(FIXTURE));
    return cached<AskStatus>("ask-status", () => reread(ASK_STATUS, undefined, HOME), HOME, 60 * 60_000);
  },
  facets: (signal?: AbortSignal, show?: Show<Facets>) => reread<Facets>(FACETS, signal, undefined, show),
  /** The neighborhoods a list can be kept to, under their boroughs. */
  hoods: (signal?: AbortSignal, show?: Show<HoodGroup[]>) => reread<HoodGroup[]>(HOODS, signal, undefined, show),
  /** The cities that have a board, New York first. */
  cities: (signal?: AbortSignal, show?: Show<City[]>) => reread<City[]>(CITIES, signal, HOME, show),
  restaurant: (entityKey: string, show?: Show<RestaurantDetail>) =>
    cached<RestaurantDetail>(`r|${entityKey}`, (s) => reread(restaurantPath(entityKey), undefined, undefined, s), undefined, TTL, show),
  /** The places people describe the same way, best first; none for many. */
  similar: (entityKey: string, show?: Show<SimilarPlace[]>) =>
    cached<SimilarPlace[]>(`sim|${entityKey}`, (s) => reread(similarPath(entityKey), undefined, undefined, s), undefined, TTL, show),
  /** The comments that put one of them beside it. */
  similarSaid: (entityKey: string, match: string) =>
    cached(`sim|${entityKey}|${match}`, () => get<SimilarSaid>(`/api/restaurants/${key(entityKey)}/similar/${key(match)}`)),
  /** Recent, firsthand, strongly negative comments, most upvoted first. */
  standoutNegatives: (entityKey: string) =>
    cached(`neg|${entityKey}`, () =>
      get<Mention[]>(`/api/restaurants/${key(entityKey)}/standout-negatives?limit=5`)),
  /** What the extractor took from one comment (t1_) or post (t3_). Memoized per item.
   *  get() adds the page's city, which picks the thread prompt whose rows are shown. */
  extraction: (itemId: string) =>
    cached(`x|${itemId}`, () => get<Extraction>(`/api/extractions/${key(itemId)}`)),
  mentions: (entityKey: string, q: CommentQuery, offset: number, limit = 50, signal?: AbortSignal, show?: Show<Page<Mention>>) =>
    reread<Page<Mention>>(
      mentionsPath(entityKey, q, offset, limit),
      signal, undefined, offset ? undefined : show,
    ),
  /** Who is signed in, and whether the site has sign-in at all. */
  me: () => reread<Me>(ME, undefined, HOME),
  account: (signal?: AbortSignal) => get<Account>("/api/me/account", signal, HOME),
  /** The places the reader keeps in one city; empty for nobody. Never memoized. */
  myPlaces: (city: string, signal?: AbortSignal) => get<MyPlace[]>("/api/me/places", signal, city),
  keepPlace: (city: string, entityKey: string, body: MyPlaceIn) =>
    send<MyPlace>("PUT", `/api/me/places/${key(entityKey)}`, body, city) as Promise<MyPlace>,
  unkeepPlace: (city: string, entityKey: string) => send<null>("DELETE", `/api/me/places/${key(entityKey)}`, undefined, city),
  /** The collections the reader made or saved, every city together. */
  myCollections: () => get<Collection[]>("/api/me/collections", undefined, HOME),
  /** Anybody's, by its link. */
  collection: (id: string, signal?: AbortSignal) => get<Collection>(`/api/collections/${key(id)}`, signal, HOME),
  saveCollection: (city: string, id: string, body: CollectionIn) => send<Collection>("PUT", `/api/me/collections/${key(id)}`, body, city) as Promise<Collection>,
  deleteCollection: (id: string) => send<null>("DELETE", `/api/me/collections/${key(id)}`, undefined, HOME),
  keepCollection: (id: string) => send<Collection>("PUT", `/api/me/collections/${key(id)}/saved`, undefined, HOME) as Promise<Collection>,
  unkeepCollection: (id: string) => send<null>("DELETE", `/api/me/collections/${key(id)}/saved`, undefined, HOME),
  /** Deletes the account and everything kept for it, and signs out. */
  forgetMe: () => send<null>("DELETE", "/api/me", undefined, HOME),
  /** One city's posts and comments, newest first. Not memoized: it is live. */
  feed: (o: { q?: string; placesOnly?: boolean; limit?: number; before?: string }, signal?: AbortSignal, city?: string, show?: Show<Feed>) => {
    const p = new URLSearchParams({ limit: String(o.limit ?? 30) });
    if (o.q) p.set("q", o.q);
    if (o.placesOnly) p.set("places_only", "true");
    if (o.before) p.set("before", o.before);
    return o.before ? get<Feed>(`/api/feed?${p}`, signal, city) : reread<Feed>(`/api/feed?${p}`, signal, city, show);
  },
};
