// An answer the browser has from before is shown at once, and asked about
// behind it.
//
// The browser's own HTTP cache is the store: it already holds every answer
// under its address, bounds itself, and is emptied by the reader's own
// "clear browsing data". The server names each answer and says to ask before
// using it (app/wire.py), so asking again costs a round trip and no download
// where nothing has changed, which is nearly always: the data moves a few
// times a day.
//
// Free of runtime imports, because the page runs it before the bundle has
// arrived (src/early.ts), and so that it can be tested (frontend/tests).

/** An answer younger than this is the answer: not worth asking about.
 *  The scores behind it move every ten minutes at most (poller.py). */
export const FRESH_MS = 60_000;
/** One older than this is not shown while the new one comes: by then it is
 *  more likely than not to be seen changing. */
export const OLD_MS = 7 * 86_400_000;
/** What is open just now is wrong within the hour, whatever the data does. */
export const OPEN_NOW_MS = 10 * 60_000;

export interface Look {
  /** The text of an answer from before, to show until `now` comes. Null when
   *  there is none, and when it is new enough to be `now` itself. Never fails. */
  kept: Promise<string | null>;
  /** The answer. */
  now: Promise<Response>;
}

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

const CLOCK = "nyceats.clock";

/**
 * How far the server's clock is ahead of this device's, in ms. An answer's age
 * is counted from the server's Date, and a device a few minutes off would
 * otherwise take every answer for an old one and ask for it twice. It is told
 * by the page itself where that has just come from the server (app/pages.py
 * Server-Timing), then by every answer that is known to have, and written
 * down, because a page out of the browser's cache tells nothing.
 */
let ahead: number | null = null;

export function clockAhead(): number {
  if (ahead !== null) return ahead;
  ahead = 0;
  try {
    ahead = Number(window.localStorage.getItem(CLOCK)) || 0;
    const page = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
    const said = page && page.transferSize > 0 ? page.serverTiming?.find((t) => t.name === "clock") : undefined;
    if (page && said?.duration) learnClock(said.duration * 1000, Date.now() - (performance.now() - page.responseStart));
  } catch {
    /* Not a browser, or one that keeps nothing: its clock is taken as it is. */
  }
  return ahead;
}

/** `server` is what its clock said when this device's said `here`. A Date has
 *  whole seconds and took a moment to arrive, so a few seconds are no news. */
export function learnClock(server: number, here: number): void {
  const now = server - here;
  if (!Number.isFinite(now) || Math.abs(now - (ahead ?? 0)) < 5000) return;
  ahead = now;
  try {
    window.localStorage.setItem(CLOCK, String(Math.round(now)));
  } catch {
    /* Learnt again on the next visit. */
  }
}

const serverNow = (): number => Date.now() + clockAhead();

/** How old an answer is by its own Date, or null where it does not say. A
 *  clock set wrong makes it older than it is or from the future; either way
 *  it is asked about, and never trusted for longer. */
export function ageOf(res: Response, now: number): number | null {
  const at = Date.parse(res.headers.get("Date") ?? "");
  return Number.isNaN(at) ? null : Math.abs(now - at);
}

const oldAfter = (url: string) => (/[?&]open_now=true/.test(url) ? OPEN_NOW_MS : OLD_MS);

/** Reads `url` from what the browser holds, whatever its age, and from the
 *  server where it holds nothing or something not fresh. */
export function look(url: string, init: RequestInit = {}, ask: Fetch = (u, i) => fetch(u, i), clock: () => number = serverNow): Look {
  // "force-cache" is the stored answer if there is one and otherwise an
  // ordinary request, so a first visit waits for nothing extra.
  const had = ask(url, { ...init, cache: "force-cache" });
  const again = () => ask(url, { ...init, cache: "no-cache" }).then((res) => {
    if (clock === serverNow) learnClock(Date.parse(res.headers.get("Date") ?? ""), Date.now());
    return res;
  });
  const read = had.then(async (res): Promise<{ kept: string | null; now: Promise<Response> | null }> => {
    const age = ageOf(res, clock());
    // A refusal is never from before: the server marks them so. If one was
    // kept all the same, it is not shown as an answer.
    if (age === null || age <= FRESH_MS) return { kept: null, now: null };
    // Read to its end first: the browser will not write the new answer over
    // the old while somebody is reading it.
    const text = await res.text().catch(() => null);
    return { kept: res.ok && age <= oldAfter(url) ? text : null, now: again() };
  });
  const now = read.then((r) => r.now ?? had);
  // Whoever wants the answer hears of the failure from `now`.
  now.catch(() => {});
  return { kept: read.then((r) => r.kept, () => null), now };
}

declare global {
  interface Window {
    /** What src/early.ts has asked for, by address, until the client takes it. */
    __early?: Map<string, Look>;
  }
}
