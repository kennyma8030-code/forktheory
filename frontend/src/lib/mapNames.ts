import type { Box } from "./pins";

// Where the map's own names stood when a view was last opened.
//
// The faces keep clear of the names (lib/pins.ts pinRoom), which are drawn
// half a second after the map is there. A reader who has been here before
// need not wait for them, nor see faces put up and taken down again: the
// same view on the same window has its names in the same places, so they are
// written down for the next visit.

const KEY = "nyceats.mapnames";
/** As many views as a reader is likely to open the site on: a city or two, on a window of a size or two. */
const VIEWS = 8;

type Store = Pick<Storage, "getItem" | "setItem">;
type Written = [view: string, rooms: number[][]][];

const theirs = (): Store | null => {
  try {
    return window.localStorage;
  } catch {
    return null; // Blocked: every visit is a first one.
  }
};

/** What makes two views the same: where the camera is and what it is seen through. */
export const viewOf = (lng: number, lat: number, zoom: number, width: number, height: number): string =>
  [lng.toFixed(4), lat.toFixed(4), zoom.toFixed(2), Math.round(width), Math.round(height)].join(" ");

function read(store: Store | null): Written {
  try {
    const all: unknown = JSON.parse(store?.getItem(KEY) ?? "[]");
    return Array.isArray(all) ? all.filter((v): v is Written[number] => Array.isArray(v) && typeof v[0] === "string" && Array.isArray(v[1])
      && v[1].every((r) => Array.isArray(r) && r.length === 4 && r.every(Number.isFinite))) : [];
  } catch {
    return [];
  }
}

/** The room the names of `view` took, or null where it has not been opened before. */
export function namesOf(view: string, store: Store | null = theirs()): Box[] | null {
  const rooms = read(store).find(([v]) => v === view)?.[1];
  return rooms ? rooms.map(([left, top, right, bottom]) => ({ left, top, right, bottom })) : null;
}

/** Writes them down, in place of the view opened longest ago. */
export function keepNames(view: string, rooms: Box[], store: Store | null = theirs()): void {
  const now = rooms.map((r) => [r.left, r.top, r.right, r.bottom].map(Math.round));
  try {
    store?.setItem(KEY, JSON.stringify([[view, now], ...read(store).filter(([v]) => v !== view)].slice(0, VIEWS)));
  } catch {
    /* Full or blocked: the next visit waits for the names again. */
  }
}
