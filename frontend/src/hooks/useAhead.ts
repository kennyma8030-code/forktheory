import { useCallback, useEffect, useRef, type PointerEvent as Pointer } from "react";
import { api, readAhead } from "../api/client";
import { whenDrawn } from "../lib/drawn";
import { Purse, mayPrefetch } from "../lib/prefetch";
import { rankingPath, rankingPinsPath } from "../lib/paths";
import { loadNames } from "../lib/search";
import { applyPatch, type Route } from "../state/route";
import { RISING_PATH } from "./useTrending";

/** Whether to read what may never be looked at. */
export const allowed = () => mayPrefetch((navigator as Navigator & { connection?: { saveData?: boolean } }).connection);

/** Runs `what` when the page has nothing better to do, `after` ms from now at
 *  the soonest. Safari has no such callback, so there it is only later. */
function whenIdle(what: () => void, after: number): () => void {
  let idle = 0;
  const timer = window.setTimeout(() => {
    if (window.requestIdleCallback) idle = window.requestIdleCallback(what, { timeout: 4000 });
    else what();
  }, after);
  return () => {
    window.clearTimeout(timer);
    if (idle) window.cancelIdleCallback(idle);
  };
}

/** How long after the list the names are asked for at the soonest. They wait
 *  for the map as well, whose tiles are wanted sooner. */
const NAMES_AFTER = 1500;

/** The longest the panels' code waits for the map, in ms. It is small, but on
 *  a slow line it came between the reader and the map's own; and a reader who
 *  opens a restaurant meanwhile only fetches it then. */
const PARTS_BY = 3000;

/**
 * Once the first screen is up (`ready`), what the reader is likely to want
 * next: the code of the panels they may open, and then the city's names and
 * words, which the search is answered from as it is typed (lib/search.ts),
 * and what Trending opens on.
 * The browser keeps both, so this is a download once and a question after.
 */
export function useAhead(city: string, ready: boolean, parts: () => void): void {
  const run = useRef(parts);
  run.current = parts;
  useEffect(() => {
    if (!ready) return;
    let here = true;
    const stop = whenIdle(() => void whenDrawn(PARTS_BY).then(() => {
      if (here) run.current();
    }), 0);
    return () => {
      here = false;
      stop();
    };
  }, [ready]);
  useEffect(() => {
    if (!ready || !allowed()) return;
    let here = true;
    const stop = whenIdle(() => {
      void whenDrawn().then(() => {
        if (!here) return;
        loadNames(city).catch(() => {});
        api.searchVocabulary(city).catch(() => {});
        void readAhead([RISING_PATH], city);
      });
    }, NAMES_AFTER);
    return () => {
      here = false;
      stop();
    };
  }, [ready, city]);
}

/** How long the pointer rests on a place before it counts as interest. Moving
 *  down the list crosses a card in less. */
const DWELL_MS = 110;
/** A list and its pins are two reads of the dearer kind, of which a caller has
 *  60 and two more a second; a restaurant is one of the 120 cheap ones. */
const LISTS = new Purse(20, 0.5);
const PLACES = new Purse(40, 1);

/**
 * Reads a restaurant while the pointer rests on its row or its pin, and as
 * soon as either is pressed, so that it is often there when the panel opens.
 * One at a time: a reader who sweeps the list is not worth a request a row.
 */
export function usePlaceAhead(city: string, hot: string | null): void {
  const busy = useRef(false);
  useEffect(() => {
    if (hot === null || !allowed()) return;
    const t = window.setTimeout(() => {
      if (busy.current || !PLACES.take()) return;
      busy.current = true;
      api.restaurant(hot).catch(() => {}).finally(() => void (busy.current = false));
    }, DWELL_MS);
    return () => window.clearTimeout(t);
  }, [city, hot]);
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      const key = e.isPrimary && e.button === 0 && e.target instanceof Element ? e.target.closest<HTMLElement>(".card[data-key]")?.dataset.key : undefined;
      // A finger that goes on to scroll will have asked for nothing much.
      if (key) api.restaurant(key).catch(() => {});
    };
    document.addEventListener("pointerdown", onDown, { passive: true, capture: true });
    return () => document.removeEventListener("pointerdown", onDown, { capture: true });
  }, []);
}

export interface Near {
  onPointerEnter: (e: Pointer) => void;
  onPointerLeave: () => void;
}

/**
 * For the buttons that change the list: `near(patch)` are the handlers that
 * read the list the button would give while the pointer rests on it. A finger
 * has no rest, so for one it is the press. Like usePlaceAhead, one at a time.
 */
export function useNear(route: Route): (patch: Partial<Route>) => Near {
  const timer = useRef(0);
  const busy = useRef(false);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return useCallback((patch) => ({
    onPointerEnter: (e) => {
      window.clearTimeout(timer.current);
      if (!allowed()) return;
      timer.current = window.setTimeout(() => {
        const next = applyPatch(route, patch);
        const path = rankingPath(next, 0);
        if (busy.current || path === rankingPath(route, 0) || !LISTS.take(2)) return;
        busy.current = true;
        void readAhead([path, rankingPinsPath(next)], next.city).finally(() => void (busy.current = false));
      }, e.pointerType === "mouse" ? DWELL_MS : 0);
    },
    onPointerLeave: () => window.clearTimeout(timer.current),
  }), [route]);
}
