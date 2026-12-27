import { useEffect, useRef } from "react";
import { api } from "../api/client";
import { mayPrefetch } from "../lib/prefetch";
import { loadNames } from "../lib/search";

const allowed = () => mayPrefetch((navigator as Navigator & { connection?: { saveData?: boolean } }).connection);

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

/** How long after the list the names are asked for: by then the map has its
 *  tiles, which are wanted sooner. */
const NAMES_AFTER = 1500;

/**
 * Once the first screen is up (`ready`), what the reader is likely to want
 * next: the code of the panels they may open, and then the city's names and
 * words, which the search is answered from as it is typed (lib/search.ts).
 * The browser keeps both, so this is a download once and a question after.
 */
export function useAhead(city: string, ready: boolean, parts: () => void): void {
  const run = useRef(parts);
  run.current = parts;
  useEffect(() => {
    if (!ready) return;
    return whenIdle(() => run.current(), 0);
  }, [ready]);
  useEffect(() => {
    if (!ready || !allowed()) return;
    return whenIdle(() => {
      loadNames(city).catch(() => {});
      api.searchVocabulary(city).catch(() => {});
    }, NAMES_AFTER);
  }, [ready, city]);
}

/** How long the pointer rests on a place before it counts as interest. Moving
 *  down the list crosses a card in less. */
const DWELL_MS = 110;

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
      if (busy.current) return;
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
