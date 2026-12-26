/**
 * Who is signed in and the places they keep, city by city.
 *
 * One store for the whole page, outside React, because the same few facts
 * are read in places that share no parent worth threading them through: a
 * card's marks, the restaurant's own page, the reader's lists, the map's pins.
 *
 * A change is shown at once and sent after. What is shown is always what the
 * API last said with the changes still on their way laid over it, so one the
 * API refuses is undone by itself, whatever else was changed meanwhile. The
 * rules for what a change is live in lib/mine.ts, which is tested; this file
 * only moves them.
 */
import { useCallback, useEffect, useSyncExternalStore } from "react";
import { api } from "../api/client";
import type { Me, MyPlace, MyPlaceIn } from "../api/types";
import { withChanges, type Change, type PlaceBase } from "../lib/mine";

export interface Mine {
  /** Null until the API has said who this is. */
  me: Me | null;
  /** The city `places` are of; null before any were asked for. */
  city: string | null;
  places: MyPlace[];
  /** The places by key, for a row or a pin asking about one. */
  byKey: Map<string, MyPlace>;
  /** Whether the city's places have come. Until they have, nothing says how
   *  a place is kept, and a change would write over what is not shown. */
  loaded: boolean;
  /** Whether they could not be read. They are asked for again by themselves. */
  failed: boolean;
  /** Every city read so far, for the profile, which lists them together. */
  kept: Readonly<Record<string, MyPlace[]>>;
  /** The cities whose places could not be read. */
  missed: readonly string[];
}

const NOBODY: MyPlace[] = [];
let state: Mine = { me: null, city: null, places: NOBODY, byKey: new Map(), loaded: false, failed: false, kept: {}, missed: [] };
const listeners = new Set<() => void>();

function set(patch: Partial<Pick<Mine, "me" | "city" | "kept" | "missed">>): void {
  const next = { ...state, ...patch };
  const read = next.city === null ? undefined : next.kept[next.city];
  const places = read ?? NOBODY;
  state = {
    ...next, places, loaded: read !== undefined, failed: read === undefined && next.city !== null && next.missed.includes(next.city),
    byKey: places === state.places ? state.byKey : new Map(places.map((p) => [p.entity_key, p])),
  };
  listeners.forEach((l) => l());
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};
const snapshot = () => state;
/** The store as it stands, for a handler that is not drawing anything. */
export const mineNow = snapshot;

let asked = false;
/** Asks who is signed in, once per page. A failure reads as nobody: the
 *  site works the same without it, only with nothing to keep. */
function loadMe(): void {
  if (asked) return;
  asked = true;
  api.me().then((me) => set({ me }), () => set({ me: { sign_in: false, email: null, picture: null } }));
}

/** One city's places behind what is shown of them. */
interface Shelf {
  /** What the API last said is kept. */
  held: MyPlace[];
  /** The latest change to each place that it has not answered yet. */
  changes: Map<string, Change>;
  /** The last request about each place. The next waits for it, so that the
   *  API cannot take two changes to one place in the wrong order. */
  sent: Map<string, Promise<unknown>>;
}
const shelves = new Map<string, Shelf>();
const draw = (city: string, { held, changes }: Shelf) =>
  set({ kept: { ...state.kept, [city]: withChanges(held, changes.values()) }, missed: state.missed.filter((c) => c !== city) });

// Counts the changes sent and answered. A list read while one was made may
// or may not have it, so it is read again.
let moves = 0;
const reading = new Set<string>();
// How many times in a row the city on screen could not be read, which spaces
// out the next tries.
let failures = 0;

function read(city: string): void {
  if (reading.has(city)) return;
  reading.add(city);
  const before = moves;
  api.myPlaces(city).then(
    (held) => {
      reading.delete(city);
      failures = 0;
      const shelf = shelves.get(city) ?? { held, changes: new Map(), sent: new Map() };
      if (moves !== before && shelves.has(city)) return read(city);
      shelf.held = held;
      shelves.set(city, shelf);
      draw(city, shelf);
    },
    () => {
      reading.delete(city);
      // What was read before still stands.
      if (shelves.has(city)) return;
      set({ missed: [...state.missed.filter((c) => c !== city), city] });
      // The marks beside every name stay shut until it has been read.
      if (state.city === city) window.setTimeout(() => state.city === city && !shelves.has(city) && read(city), Math.min(60_000, 3_000 * 2 ** failures++));
    },
  );
}

/** Makes a change and sends it. Resolves to why the API refused it, or to
 *  null where it did not, or where a later change to the place replaced it. */
function change(city: string | null, key: string, body: MyPlaceIn | null, base: PlaceBase | null): Promise<string | null> {
  if (!city || !state.me?.email) return Promise.resolve(null);
  const shelf = shelves.get(city);
  // Not read yet, so what is kept there is not known, and could be lost.
  if (!shelf) return Promise.resolve("The places kept in this city have not been read");
  const made: Change = { key, body, base };
  // Out and in again: the last one made is drawn first in the list.
  shelf.changes.delete(key);
  shelf.changes.set(key, made);
  moves++;
  draw(city, shelf);
  const sent: Promise<MyPlace | null> = (shelf.sent.get(key) ?? Promise.resolve()).then(() => (body ? api.keepPlace(city, key, body) : api.unkeepPlace(city, key)));
  shelf.sent.set(key, sent.catch(() => undefined));
  const answered = (): boolean => {
    moves++;
    const last = shelf.changes.get(key) === made;
    if (last) {
      shelf.changes.delete(key);
      shelf.sent.delete(key);
    }
    return last;
  };
  return sent.then(
    (saved) => {
      const rest = shelf.held.filter((p) => p.entity_key !== key);
      shelf.held = saved ? [saved, ...rest] : rest;
      answered();
      draw(city, shelf);
      return null;
    },
    (e: unknown) => {
      if (!answered()) return null;
      draw(city, shelf);
      return e instanceof Error ? e.message : String(e);
    },
  );
}

/** Keeps a place as `body`, in the city on screen unless another is named.
 *  `base` is what the list shows of it until the API answers with its own row. */
export const keep = (entityKey: string, body: MyPlaceIn, base: PlaceBase, city = state.city) => change(city, entityKey, body, base);

/** Lets go of a place. */
export const unkeep = (entityKey: string, city = state.city) => change(city, entityKey, null, null);

/** Deletes the account and everything kept for it. The page is loaded again
 *  afterwards: the session is gone with it, and every view should say so. */
export async function forgetMe(): Promise<void> {
  await api.forgetMe();
  window.location.assign(window.location.pathname + window.location.search);
}

/** The store, read by a component. `city` is the city whose places it
 *  wants loaded, or null where it only reads what is there. */
export function useMine(city: string | null = null): Mine {
  const now = useSyncExternalStore(subscribe, snapshot, snapshot);
  useEffect(loadMe, []);
  const email = now.me?.email ?? null;
  useEffect(() => {
    if (!city || !email || state.city === city) return;
    set({ city });
    read(city);
  }, [city, email]);
  return now;
}

/** Has every one of `cities` read, for the profile. Hands back how to ask
 *  again for the ones that could not be. */
export function useEveryCity(cities: readonly string[] | null): () => void {
  const email = useMine().me?.email ?? null;
  const names = cities?.join("|") ?? "";
  useEffect(() => {
    if (email && names) names.split("|").forEach(read);
  }, [email, names]);
  return useCallback(() => state.missed.forEach(read), []);
}

/** Asks again for the city on screen, where it could not be read. */
export const readAgain = (): void => {
  if (state.city) read(state.city);
};

/** Where signing in goes, coming back to the view the reader is on. */
export const signInHref = (): string => `/auth/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
export const SIGN_OUT_HREF = "/auth/logout";
export const EXPORT_HREF = "/api/me/export";
