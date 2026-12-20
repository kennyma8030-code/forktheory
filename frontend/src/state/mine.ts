/**
 * Who is signed in and the places they keep in the city on screen.
 *
 * One store for the whole page, outside React, because the same few facts
 * are read in places that share no parent worth threading them through: a
 * row's mark, the restaurant's own box, the rail's lists, the map's pins.
 *
 * A change is shown at once and sent after. If the API refuses it the list
 * goes back to what the API last said and the refusal is kept as `error`,
 * for the box that made the change to show. The rules for what a change is
 * live in lib/mine.ts, which is tested; this file only moves them.
 */
import { useEffect, useSyncExternalStore } from "react";
import { api } from "../api/client";
import type { Me, MyPlace, MyPlaceIn } from "../api/types";
import { keptAs } from "../lib/mine";

export interface Mine {
  /** Null until the API has said who this is. */
  me: Me | null;
  /** The city `places` are of; null before any were asked for. */
  city: string | null;
  places: MyPlace[];
  /** The places by key, for a row or a pin asking about one. */
  byKey: Map<string, MyPlace>;
  /** Whether the city's places have come (or there is nobody to have any). */
  loaded: boolean;
  /** Why the last change did not hold, until the next one. */
  error: string | null;
}

const NOBODY: MyPlace[] = [];
let state: Mine = { me: null, city: null, places: NOBODY, byKey: new Map(), loaded: false, error: null };
const listeners = new Set<() => void>();

function set(patch: Partial<Mine>): void {
  const places = patch.places ?? state.places;
  state = { ...state, ...patch, byKey: patch.places ? new Map(places.map((p) => [p.entity_key, p])) : state.byKey };
  listeners.forEach((l) => l());
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};
const snapshot = () => state;

let asked = false;
/** Asks who is signed in, once per page. A failure reads as nobody: the
 *  site works the same without it, only with nothing to keep. */
function loadMe(): void {
  if (asked) return;
  asked = true;
  api.me().then((me) => set({ me }), () => set({ me: { sign_in: false, email: null } }));
}

// Counts the reads of places, so an answer that comes back after the city
// changed, or after a newer change was made, is dropped.
let turn = 0;

function loadPlaces(city: string): void {
  const mine = ++turn;
  set({ city, places: NOBODY, loaded: false, error: null });
  api.myPlaces(city).then(
    (places) => void (mine === turn && set({ places, loaded: true })),
    () => void (mine === turn && set({ loaded: true })),
  );
}

function refuse(city: string, e: unknown): void {
  const error = e instanceof Error ? e.message : String(e);
  // Back to what the API holds, which is the only thing known to be true.
  const mine = ++turn;
  api.myPlaces(city).then(
    (places) => void (mine === turn && set({ places, error })),
    () => void (mine === turn && set({ error })),
  );
}

/** Keeps a place as `body`. `base` is what the list shows of it until the
 *  API answers with its own row. */
export function keep(entityKey: string, body: MyPlaceIn, base: Pick<MyPlace, "name" | "cuisine" | "location" | "pct">): void {
  const city = state.city;
  if (!city || !state.me?.email) return;
  const mine = ++turn;
  set({ places: keptAs(state.places, entityKey, body, base), error: null });
  api.keepPlace(city, entityKey, body).then(
    (saved) => {
      if (mine !== turn) return; // a newer change is already on screen
      set({ places: [saved, ...state.places.filter((p) => p.entity_key !== entityKey)] });
    },
    (e: unknown) => void (mine === turn && refuse(city, e)),
  );
}

export function unkeep(entityKey: string): void {
  const city = state.city;
  if (!city || !state.me?.email) return;
  const mine = ++turn;
  set({ places: state.places.filter((p) => p.entity_key !== entityKey), error: null });
  api.unkeepPlace(city, entityKey).catch((e: unknown) => void (mine === turn && refuse(city, e)));
}

/** A place in `city` was changed from the profile page, which lists every
 *  city and so goes to the API itself. If that is the city held here, what
 *  is held is out of date: it is let go, and read again on the next visit. */
export function changedElsewhere(city: string): void {
  if (state.city !== city) return;
  ++turn;
  set({ city: null, places: NOBODY, loaded: false, error: null });
}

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
    if (city && email && state.city !== city) loadPlaces(city);
  }, [city, email]);
  return now;
}

/** Where signing in goes, coming back to the view the reader is on. */
export const signInHref = (): string => `/auth/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
export const SIGN_OUT_HREF = "/auth/logout";
export const EXPORT_HREF = "/api/me/export";
