/**
 * The collections a reader made or saved, and the one a link opened.
 *
 * One store for the page, outside React, like state/mine.ts. A change is
 * drawn at once and sent after: words as they are typed wait for a pause, and
 * what is sent is always the collection whole, as it stands when its turn
 * comes, so there is nothing to put together from parts.
 */
import { useEffect, useSyncExternalStore } from "react";
import { api, ApiError } from "../api/client";
import type { Collection, CollectionPlace } from "../api/types";
import { toast } from "../components/ui/Toast";
import { answered, asSent, draft, idFrom, isBlank } from "../lib/collections";
import { useMine } from "./mine";

interface Shelf {
  /** The reader's page of them, latest first. Null until it has been read. */
  list: Collection[] | null;
  failed: boolean;
  /** Ones opened by link that are not on that page; null where there is none. */
  seen: Readonly<Record<string, Collection | null>>;
  /** The one that could not be read. */
  missed: string;
}
let state: Shelf = { list: null, failed: false, seen: {}, missed: "" };
const listeners = new Set<() => void>();
const set = (patch: Partial<Shelf>) => {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
};
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};
const snapshot = () => state;

const find = (id: string) => state.list?.find((c) => c.id === id) ?? null;
const swap = (id: string, by: (c: Collection) => Collection) => set({ list: state.list?.map((c) => (c.id === id ? by(c) : c)) ?? null });

/** How long typing has to rest before it is sent. */
const REST_MS = 500;
/** The saves waiting for that, by collection. */
const waiting = new Map<string, number>();
/** The last request about each. The next waits for it, so that two cannot
 *  arrive the wrong way round. */
const sent = new Map<string, Promise<unknown>>();
/** Made here and not sent yet, so the API has nothing by that id to delete. */
const unsent = new Set<string>();
// Counts the changes made and answered: a page read while one was on its way
// may or may not have it, and is read again.
let moves = 0;
let reading = false;

function read(): void {
  if (reading) return;
  reading = true;
  const before = moves;
  api.myCollections().then(
    (list) => {
      reading = false;
      if (before !== moves || waiting.size) return state.list ? undefined : read();
      // One just begun has not been sent, and is not in the answer.
      set({ list: [...(state.list ?? []).filter((c) => unsent.has(c.id)), ...list], failed: false });
    },
    () => {
      reading = false;
      set({ failed: state.list === null });
    },
  );
}

/** Runs `what` after everything already sent about `id`. One refused is said
 *  to be, and `undo` puts the page right again where it can. */
function after(id: string, what: () => Promise<unknown> | undefined, undo?: () => void): void {
  const next = (sent.get(id) ?? Promise.resolve()).then(what).catch((e: unknown) => {
    moves++;
    undo?.();
    toast("close", `Not saved: ${e instanceof Error ? e.message : String(e)}`);
  });
  sent.set(id, next);
}

/** Sends one as it stands. Where that fails the reader's words stay on the
 *  page, and go with the next change: they are worth more than being right
 *  about what is saved, which the toast is. */
function push(id: string): void {
  window.clearTimeout(waiting.get(id));
  waiting.delete(id);
  after(id, () => {
    const c = find(id);
    if (!c || (unsent.has(id) && isBlank(c))) return;
    return api.saveCollection(c.subreddit, id, asSent(c)).then((said) => {
      unsent.delete(id);
      moves++;
      swap(id, (now) => answered(now, said));
    });
  });
}

// Left with something still waiting: sent now, since there may be no later.
document.addEventListener("visibilitychange", () => document.visibilityState === "hidden" && [...waiting.keys()].forEach(push));

/** Changes one of the reader's own. `typing` waits for a pause in it. */
export function change(id: string, next: Partial<Pick<Collection, "name" | "about" | "places" | "subreddit">>, typing = false): void {
  moves++;
  swap(id, (c) => ({ ...c, ...next }));
  if (!typing) return push(id);
  window.clearTimeout(waiting.get(id));
  waiting.set(id, window.setTimeout(() => push(id), REST_MS));
}

/** Changes its restaurants, from what they are now and not from what a page
 *  drew a moment ago: taking a removal back keeps what was done since. */
export const changePlaces = (id: string, by: (places: CollectionPlace[]) => CollectionPlace[]): void => {
  const c = find(id);
  if (c) change(id, { places: by(c.places) });
};

/** Begins one, and says its id. The API hears of it once there is something in it. */
export function begin(city: string): string {
  const id = idFrom(crypto.getRandomValues(new Uint8Array(16)));
  unsent.add(id);
  set({ list: [draft(id, city, new Date().toISOString()), ...(state.list ?? [])] });
  return id;
}

/** Lets go of any that were begun and left with nothing in them. */
export function tidy(): void {
  const list = state.list?.filter((c) => !(unsent.has(c.id) && isBlank(c)));
  if (list && list.length !== state.list?.length) set({ list });
}

/** Takes one off the reader's page: their own is deleted, and somebody else's
 *  no longer saved. Says so, with the way to take it back. */
export function drop(id: string): void {
  const at = state.list?.findIndex((c) => c.id === id) ?? -1, c = find(id);
  if (!c) return;
  moves++;
  window.clearTimeout(waiting.get(id));
  waiting.delete(id);
  const shown = () => {
    const list = state.list ?? [];
    if (!find(id)) set({ list: [...list.slice(0, at), c, ...list.slice(at)] });
  };
  const back = () => {
    moves++;
    shown();
    if (c.own) push(id);
    else after(id, () => api.keepCollection(id).then(() => void moves++));
  };
  set({ list: state.list!.filter((o) => o.id !== id), seen: c.own ? state.seen : { ...state.seen, [id]: { ...c, saved: false } } });
  after(id, () => {
    if (!c.own) return api.unkeepCollection(id).then(() => void moves++);
    if (unsent.has(id)) return;
    return api.deleteCollection(id).then(() => void moves++);
  }, shown);
  toast(c.own ? "trash" : "close", c.own ? `${c.name || "Collection"} deleted` : "No longer in your collections", back);
}

/** Saves somebody else's among the reader's own. */
export function keepIt(c: Collection): void {
  moves++;
  const kept = { ...c, saved: true }, was = state.list;
  set({ list: was && [kept, ...was], seen: { ...state.seen, [c.id]: kept } });
  after(c.id, () => api.keepCollection(c.id).then(() => void moves++), () => set({ list: state.list?.filter((o) => o.id !== c.id) ?? null, seen: { ...state.seen, [c.id]: c } }));
  toast("check", "Saved to your collections");
}

/** The reader's page of them, read again each time it is opened: what others
 *  made can have changed. Null for the list while it is on its way. */
export function useCollections(on: boolean): Shelf & { retry: () => void } {
  const now = useSyncExternalStore(subscribe, snapshot, snapshot);
  const email = useMine().me?.email ?? null;
  useEffect(() => {
    if (on && email) read();
  }, [on, email]);
  return { ...now, retry: read };
}

export type Opened = { c: Collection; is: "here" } | { c: null; is: "coming" | "none" | "failed" | "gone" };

/** The collection a link names, whosever it is. "gone" is one that is not
 *  there, and "none" is no link at all. */
export function useCollection(id: string): Opened & { retry: () => void } {
  const now = useSyncExternalStore(subscribe, snapshot, snapshot);
  const me = useMine().me;
  const mine = id ? now.list?.find((c) => c.id === id) ?? null : null;
  // Whether it is the reader's own is known once their page has come.
  const ready = id !== "" && me !== null && (!me.email || now.list !== null || now.failed);
  // A link opened first, with the page of them never seen.
  const wants = id !== "" && Boolean(me?.email) && state.list === null;
  useEffect(() => {
    if (wants) read();
  }, [wants]);
  const fetchIt = () => {
    set({ missed: "" });
    api.collection(id).then(
      (c) => set({ seen: { ...state.seen, [id]: c } }),
      (e: unknown) => (e instanceof ApiError && (e.status === 404 || e.status === 422) ? set({ seen: { ...state.seen, [id]: null } }) : set({ missed: id })),
    );
  };
  const asks = ready && !mine;
  useEffect(() => {
    if (asks) fetchIt();
  }, [asks, id]);
  const c = mine ?? (id ? now.seen[id] : undefined);
  if (!id) return { c: null, is: "none", retry: fetchIt };
  if (c) return { c, is: "here", retry: fetchIt };
  return { c: null, is: now.missed === id ? "failed" : c === null ? "gone" : "coming", retry: fetchIt };
}
