// The last things looked up in a city, kept in the browser for the search to
// offer before anything is typed (search/SearchBar.tsx). Free of React, so the
// rules can be tested on their own (frontend/tests).

export type Recent = { kind: "place"; key: string } | { kind: "search"; text: string } | { kind: "ask"; text: string };

const KEEP = 5;
const name = (city: string) => `forktheory.recent.v1|${city}`;
const same = (a: Recent, b: Recent) =>
  (a.kind === "place" ? b.kind === "place" && a.key === b.key : b.kind !== "place" && b.kind === a.kind && a.text.toLowerCase() === b.text.toLowerCase());

/** What was kept, newest first. Anything not in the shape written here (an
 *  older build's, another script's) is passed over rather than trusted. */
export function loadRecent(store: Storage | null, city: string): Recent[] {
  try {
    const v: unknown = JSON.parse(store?.getItem(name(city)) ?? "[]");
    if (!Array.isArray(v)) return [];
    return v.filter((r): r is Recent => !!r && ((r.kind === "place" && typeof r.key === "string") || ((r.kind === "search" || r.kind === "ask") && typeof r.text === "string"))).slice(0, KEEP);
  } catch {
    return [];
  }
}

/** Puts one at the front, where it was already or not. */
export function addRecent(store: Storage | null, city: string, r: Recent): void {
  try {
    store?.setItem(name(city), JSON.stringify([r, ...loadRecent(store, city).filter((x) => !same(x, r))].slice(0, KEEP)));
  } catch {
    /* full or blocked: it just is not remembered */
  }
}
