import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, forgetPage, peekPage } from "../api/client";
import type { BoardResponse, LedgerItem, LedgerResponse, PinRow, RatingLines, WindowDays } from "../api/types";
import { boardsPath, ledgerParams, rankingPath } from "../lib/paths";
import { NO_TAIL, RANKING_PAGE, hasMore, sharesFirstPage, withPage, type Tail } from "../lib/paging";
import { poolToDraw } from "../lib/pins";
import { sortOf } from "../lib/sorts";
import { DEFAULT_SORT, ledgerFilters, type Route } from "../state/route";
import { useFetch } from "./useFetch";

interface Ranked {
  items: LedgerItem[];
  total: number;
  lines: RatingLines | null;
  /** The rows were kept to an area of the map (the answer's own bbox), so
   *  they are part of the city's list, not all of it. This describes the
   *  rows on screen, which while a new list loads are still the previous
   *  one's, whatever has been asked for since: App.tsx's `zone` is what is
   *  asked for. */
  areaRows: boolean;
}

export interface Ranking extends Ranked {
  /** Names the whole list asked for, by city, sort and filters, whatever
   *  area it is kept to: what its default view is remembered under (App.tsx). */
  list: string;
  /** The period the counts cover: the route's, or the sort's own. */
  window: WindowDays;
  /** False while `items` are the previous query's, shown dimmed until this one answers. */
  current: boolean;
  loading: boolean;
  error: string | null;
  retry: () => void;
  /** The first page alone: what the map frames, so that reading further
   *  down the list does not move the map. */
  lead: LedgerItem[];
  /** Where the list's places are, far past the rows loaded so far, for the
   *  map to pin. Null until it answers, and if it does not: the map then
   *  pins the loaded rows. */
  pool: PinRow[] | null;
  /** Whether the pool answers the same list as the rows on screen, so its
   *  positions are the rows' numbers. False while the pool held on screen
   *  is the last list's, or the new one's ahead of its rows: drawn, but not
   *  numbered against rows it does not match. */
  poolNumbered: boolean;
  /** Whether the list goes on past the rows loaded so far. */
  hasMore: boolean;
  /** The next page is on its way, or waits for today's first one. */
  loadingMore: boolean;
  /** Why the next page did not arrive. The rows already shown stay. */
  moreError: string | null;
  /** Asks for the next page; does nothing while one is on its way. */
  loadMore: () => void;
}

// A failed pins request is asked again by itself this many times, this long
// after it failed: longer than the API waits behind another request's
// ranking (queries.LEDGER_CACHE_WAIT), so that ranking is cached by then.
const PIN_RETRIES = 1;
const PIN_RETRY_MS = 5000;

const NONE: Ranked ={ items: [], total: 0, lines: null, areaRows: false };

// The rows after the first page, for the query named by `key`.
interface More {
  key: string | null;
  tail: Tail<LedgerItem>;
  loading: boolean;
  error: string | null;
}

const NO_MORE: More = { key: null, tail: NO_TAIL, loading: false, error: null };
const keyOf = (i: LedgerItem) => i.entity_key;

// A city opened fresh: its default sort, that sort's own period, no filters.
// Only this first page is shared with the landing page's read-ahead
// (hooks/usePrefetch.ts); anything the reader has narrowed, and every page
// after the first, is asked for as it always was.
const isDefault = (r: Route) =>
  r.sort === DEFAULT_SORT && r.window === null && !r.topic && !r.cuisine && !r.borough && !r.hood && !r.price && !r.openNow && !r.goods.length && !r.needs.length && !r.flaws.length;

// One Ranked per answer, so the list a memo hit draws and the one the load
// returns for the same answer are the same objects and nothing downstream
// sees a change.
const shapes = new WeakMap<object, Ranked>();
function shaped(d: BoardResponse | LedgerResponse): Ranked {
  let r = shapes.get(d);
  if (!r) shapes.set(d, (r = { items: d.items, total: d.total, lines: "lines" in d ? d.lines : null, areaRows: d.bbox != null }));
  return r;
}

/** One page of `route`'s ranking, kept to the map area `bbox` if one is
 *  given. The first page of a freshly opened city, with no area, is shared
 *  with whoever else asks for it (api/client.ts). `show` is handed the page
 *  as it was on an earlier visit, while today's is read. */
export async function readRanking(route: Route, offset: number, signal?: AbortSignal, bbox = "", show?: (kept: Ranked) => void): Promise<Ranked> {
  const sort = sortOf(route.sort);
  const window = route.window ?? sort.window;
  const share = sharesFirstPage(offset, bbox, isDefault(route));
  const kept = show && ((d: BoardResponse | LedgerResponse) => show(shaped(d)));
  if (sort.board) {
    return shaped(await api.boards(sort.board, window, route, signal, RANKING_PAGE, route.city, offset, share, bbox, kept));
  }
  return shaped(await api.ledger(ledgerFilters(route, window), signal, RANKING_PAGE, route.city, offset, share, bbox, kept));
}

/** The first page, if the landing page has already read it. */
function readyRanking(route: Route, bbox: string): Ranked | undefined {
  if (!sharesFirstPage(0, bbox, isDefault(route))) return undefined;
  const d = peekPage<BoardResponse | LedgerResponse>(rankingPath(route, 0), route.city);
  return d && shaped(d);
}

/**
 * The one ranked list the city view shows, for whichever sort is chosen,
 * read a page at a time down to its last place. The list and the map's pins
 * are both drawn from this, so they cannot disagree. `enabled` is false on
 * the landing page, which has no list. `bbox` (lib/zone.ts boxParam) keeps it
 * to the area of the map the reader has zoomed in on; empty, the whole city.
 * The area is applied by the API to the whole list, not to the rows already
 * here: only the API has read past them.
 */
export function useRanking(route: Route, enabled: boolean, bbox = ""): Ranking {
  const sort = sortOf(route.sort);
  const window = route.window ?? sort.window;
  const [attempt, setAttempt] = useState(0);
  const filters = ledgerFilters(route, window);
  // Everything the answer depends on. The city is in it so one city's rows
  // never stand in for another's while the next loads.
  const query = sort.board
    ? boardsPath(sort.board, window, route)
    : ledgerParams(filters);
  const list = `${route.city}|${query}`;
  const key = enabled ? `${list}|${bbox}|${attempt}` : null;

  const page = (offset: number, signal: AbortSignal, show?: (kept: Ranked) => void) => readRanking(route, offset, signal, bbox, show);
  const pageRef = useRef(page);
  pageRef.current = page;

  const state = useFetch<Ranked>(key, (signal, show) => page(0, signal, show), () => readyRanking(route, bbox));
  // The same list's places for the map, asked for beside its first page. A
  // page is fifty rows of a list of thousands, and pins for those alone lie
  // in a heap on the best-known streets and leave the rest of the map bare.
  // Kept to the same map area, so its positions are the area's rows' numbers.
  // Asked again with the list (a new key, or the rows' retry), and once more
  // by itself after a failure: the API answers 503 to a request that waited
  // too long behind another's ranking of the same list, which by the second
  // ask is usually cached, and the map should not stay on a page of pins.
  const [pinTry, setPinTry] = useState<{ key: string | null; n: number }>({ key: null, n: 0 });
  const tries = pinTry.key === key ? pinTry.n : 0;
  const placed = useFetch<PinRow[]>(key && `${key}#${tries}`, (signal, show) =>
    (sort.board ? api.boardPins(sort.board, route, signal, bbox, show) : api.ledgerPins(filters, signal, bbox, show)));
  useEffect(() => {
    if (!placed.error || !key || tries >= PIN_RETRIES) return;
    const t = setTimeout(() => setPinTry({ key, n: tries + 1 }), PIN_RETRY_MS);
    return () => clearTimeout(t);
  }, [placed.error, key, tries]);

  // ---- The pages after the first. They belong to one key: a new sort or
  // filter drops them, and an answer for the old one is thrown away, because
  // an offset in one ordering means nothing in another. ----
  const [more, setMore] = useState<More>(NO_MORE);
  const ctl = useRef<AbortController | null>(null);
  useEffect(() => {
    setMore(NO_MORE);
    return () => ctl.current?.abort();
  }, [key]);

  const first = state.current && state.data && !state.error ? state.data : null;
  const tail = first && more.key === key ? more.tail : NO_TAIL;
  // A page from an earlier visit is not built on: the ones after it are
  // today's, and its own rows may be about to change places with them.
  const further = first !== null && hasMore(first.items.length, tail);
  const loadingMore = more.key === key && more.loading;

  const loadMore = useCallback(() => {
    if (!first || !key || !further || loadingMore || state.refreshing) return;
    ctl.current?.abort();
    const c = new AbortController();
    ctl.current = c;
    setMore({ key, tail, loading: true, error: null });
    pageRef.current(first.items.length + tail.fetched, c.signal).then(
      (d) => {
        if (!c.signal.aborted) setMore({ key, tail: withPage(first.items, tail, d.items, keyOf, d.total), loading: false, error: null });
      },
      (e: unknown) => {
        if (!c.signal.aborted) setMore({ key, tail, loading: false, error: e instanceof Error ? e.message : String(e) });
      },
    );
  }, [first, key, further, loadingMore, tail, state.refreshing]);

  // The previous list only while this one is loading in the same city, and
  // never after a failure: nothing may sit under a heading it was not ranked for.
  const sameCity = state.dataKey?.startsWith(`${route.city}|`) ?? false;
  const shown = state.data && !state.error && (state.current || (state.loading && sameCity)) ? state.data : NONE;
  const items = useMemo(() => (tail.items.length ? [...shown.items, ...tail.items] : shown.items), [shown.items, tail.items]);
  // A retry has to reach the API, so the shared first page is dropped first.
  const forget = useRef(() => {});
  // Only the whole city's first page is shared: a list kept to an area
  // never read it, and dropping it would send the whole city back to the API.
  forget.current = () => {
    if (sharesFirstPage(0, bbox, isDefault(route))) forgetPage(rankingPath(route, 0), route.city);
  };
  const retry = useCallback(() => {
    forget.current();
    setAttempt((n) => n + 1);
  }, []);
  // The places to pin, and whether their positions number the pins against
  // the rows on screen (lib/pins.ts poolToDraw).
  const asked = placed.dataKey ? placed.dataKey.slice(0, placed.dataKey.lastIndexOf("#")) : null;
  const { pool, numbered: poolNumbered } = poolToDraw({
    places: placed.data, failed: placed.error !== null, loading: placed.loading, asked,
    rows: shown === NONE ? null : state.dataKey, current: key, city: route.city,
  });

  return {
    items, total: tail.total ?? shown.total, lines: shown.lines, lead: shown.items, pool, poolNumbered, areaRows: shown.areaRows, list,
    window, current: state.current, loading: state.loading, error: state.error, retry,
    hasMore: further, loadingMore: loadingMore || state.refreshing, moreError: more.key === key ? more.error : null, loadMore,
  };
}
