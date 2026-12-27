import { useCallback, useEffect, useMemo, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { api } from "../api/client";
import type { FeedItem, LedgerItem } from "../api/types";
import { risingPins, saidPins, withOlder, type TrendPin } from "../lib/trending";
import { ledgerPath } from "../lib/paths";
import { DEFAULT_FILTERS, type Filters } from "../state/filters";

export type TrendTab = "rising" | "said";

/** The days a rise is measured over, against as many before them. */
export const RISE_DAYS = 30;
const RISING = 30;
const RISE: Filters = { ...DEFAULT_FILTERS, category: "rising", window: RISE_DAYS };
/** What the page opens on, for whoever reads it ahead (hooks/useAhead.ts). */
export const RISING_PATH = ledgerPath(RISE, RISING);
const SAID = 30;

/** One of the page's two lists, in one city. */
export interface TrendList<T> {
  /** Null until it has answered. */
  items: T[] | null;
  loading: boolean;
  /** The last request failed: the first, or with `items`, the one for more. */
  error: string | null;
  ended: boolean;
}

export interface Trending {
  tab: TrendTab;
  setTab: (tab: TrendTab) => void;
  rising: TrendList<LedgerItem>;
  said: TrendList<FeedItem>;
  /** Asks again for the open tab's list, or for the comments past the last. */
  load: () => void;
  /** The places of the open tab, and those of its first page, which the map
   *  frames: it should not move each time the reader scrolls to more. */
  pins: TrendPin[];
  lead: TrendPin[];
}

type Lists<T> = Record<string, TrendList<T>>;
const UNREAD: TrendList<never> = { items: null, loading: true, error: null, ended: false };
const NO_PINS: TrendPin[] = [];

/**
 * The Trending page's two lists, each read when its tab is first opened and
 * kept for the visit, so that coming back to the page finds it as it was.
 * `city` is null while the page is not open. A request under way is let
 * finish when the reader leaves: the rising list can take most of a minute
 * when nobody has asked for it lately, and is there for them when they return.
 */
export function useTrending(city: string | null): Trending {
  const [tab, setTab] = useState<TrendTab>("rising");
  const [risings, setRisings] = useState<Lists<LedgerItem>>({});
  const [saids, setSaids] = useState<Lists<FeedItem>>({});
  const flying = useRef(new Set<string>());

  const read = useCallback(<T,>(id: string, of: string, put: Dispatch<SetStateAction<Lists<T>>>, ask: (show: (kept: T[]) => void) => Promise<T[]>, join: (had: T[], got: T[]) => T[], size: number) => {
    const patch = (next: (was: TrendList<T>) => TrendList<T>) => put((all) => ({ ...all, [of]: next(all[of] ?? UNREAD) }));
    flying.current.add(id);
    patch((was) => ({ ...was, loading: true, error: null }));
    // The list as it was on an earlier visit stands in for today's, and is then replaced by it, not joined.
    let kept: T[] | null = null;
    ask((items) => patch((was) => (was.items ? was : { ...was, items: (kept = items) }))).then(
      (got) => patch((was) => ({ items: join(was.items === kept ? [] : was.items ?? [], got), loading: false, error: null, ended: got.length < size })),
      (e: unknown) => patch((was) => ({ ...was, loading: false, error: e instanceof Error ? e.message : String(e) })),
    ).finally(() => flying.current.delete(id));
  }, []);

  const rising = (city && risings[city]) || UNREAD;
  const said = (city && saids[city]) || UNREAD;
  const last = said.items?.[said.items.length - 1]?.cursor;

  const load = useCallback(() => {
    const id = `${city}|${tab}`;
    if (!city || flying.current.has(id)) return;
    if (tab === "rising") {
      read(id, city, setRisings, (show) => api.ledger(RISE, undefined, RISING, city, 0, false, "", (d) => show(d.items)).then((d) => d.items), (_, got) => got, RISING);
    } else {
      read(id, city, setSaids, (show) => api.feed({ placesOnly: true, limit: SAID, before: last }, undefined, city, (d) => show(d.items)).then((d) => d.items), withOlder, SAID);
    }
  }, [city, tab, last, read]);

  // Asked for on opening, once: a list that failed waits for the reader.
  const unread = city !== null && !(tab === "rising" ? risings[city] : saids[city]);
  useEffect(() => {
    if (unread) load();
  }, [unread, load]);

  const pins = useMemo(() => (tab === "rising" ? risingPins(rising.items ?? []) : saidPins(said.items ?? [])), [tab, rising.items, said.items]);
  const lead = useMemo(() => (tab === "rising" ? pins : saidPins((said.items ?? []).slice(0, SAID))), [tab, pins, said.items]);
  return { tab, setTab, rising, said, load, pins: city ? pins : NO_PINS, lead: city ? lead : NO_PINS };
}
