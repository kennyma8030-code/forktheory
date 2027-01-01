import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { PinRow } from "../api/types";
import { PIN_LIMIT } from "../lib/paging";
import { sortOf } from "../lib/sorts";
import { around, boxParam, isKnown, type Box } from "../lib/zone";
import { ledgerFilters, type Route } from "../state/route";

interface Known {
  /** The list these are places of (useRanking's `list`). */
  list: string;
  rows: PinRow[];
  keys: Set<string>;
  /** The areas all of whose places are in `rows`. */
  areas: Box[];
}

const NONE: PinRow[] = [];

/**
 * The places of the list that are in the part of the map the reader has moved
 * to, past the ones the whole list gives the map (PIN_LIMIT). Those are its
 * best placed three thousand, a thin scatter once the reader is down among
 * the streets of one neighbourhood, where the API knows of two or three
 * times as many.
 *
 * `view` is where the reader's last move came to rest, or null before one.
 * It changes nothing but the map: the list beside it stays the whole city's
 * until the reader asks for the area (App.tsx searchArea). Places are kept
 * as the reader moves on, so the way back asks for nothing, and are dropped
 * when the list changes. Their positions are counted within the area they
 * were asked for, so they say nothing about the list beside the map.
 *
 * A failure is not shown: the map has its first places still, and the next
 * move asks again.
 */
export function useNearby(route: Route, list: string, view: Box | null): PinRow[] {
  const [known, setKnown] = useState<Known | null>(null);
  const now = useRef({ route, known });
  now.current = { route, known };
  const west = view?.west, south = view?.south, east = view?.east, north = view?.north;
  useEffect(() => {
    if (west === undefined || south === undefined || east === undefined || north === undefined) return;
    const seen = { west, south, east, north };
    const { route, known } = now.current;
    const area = around(seen);
    if (!area || (known?.list === list && isKnown(seen, known.areas))) return;
    const ctl = new AbortController();
    const sort = sortOf(route.sort);
    const asked = sort.board
      ? api.boardPins(sort.board, route, ctl.signal, boxParam(area))
      : api.ledgerPins(ledgerFilters(route, route.window ?? sort.window), ctl.signal, boxParam(area));
    asked.then((rows) => {
      if (ctl.signal.aborted) return;
      setKnown((was) => {
        const held = was?.list === list ? was : { list, rows: NONE, keys: new Set<string>(), areas: [] };
        const fresh = rows.filter((r) => !held.keys.has(r[1]));
        return {
          list,
          rows: fresh.length ? [...held.rows, ...fresh] : held.rows,
          keys: fresh.length ? new Set([...held.keys, ...fresh.map((r) => r[1])]) : held.keys,
          // A full answer was cut short: closer in, there is more to ask for.
          areas: rows.length < PIN_LIMIT ? [...held.areas, area] : held.areas,
        };
      });
    }, () => {});
    return () => ctl.abort();
  }, [list, west, south, east, north]);
  return known?.list === list ? known.rows : NONE;
}
