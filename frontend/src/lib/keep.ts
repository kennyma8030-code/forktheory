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

/** An answer younger than this is the answer: not worth asking about. A
 *  minute, as long as the server itself keeps a ranking (app/rankcache.py). */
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

/** How old an answer is by its own Date, and by how old it was when it was
 *  sent (Age: the server keeps some too, app/shared.py), or null where it does not say. A
 *  clock set wrong makes it older than it is or from the future; either way
 *  it is asked about, and never trusted for longer. */
export function ageOf(res: Response, now: number): number | null {
  const at = Date.parse(res.headers.get("Date") ?? "");
  return Number.isNaN(at) ? null : Math.abs(now - at) + (Number(res.headers.get("Age")) || 0) * 1000;
}

const oldAfter = (url: string) => (/[?&]open_now=true/.test(url) ? OPEN_NOW_MS : OLD_MS);

/** Reads `url` from what the browser holds, whatever its age, and from the
 *  server where it holds nothing or something not fresh. */
export function look(url: string, init: RequestInit = {}, ask: Fetch = (u, i) => fetch(u, i), clock: () => number = Date.now): Look {
  // "force-cache" is the stored answer if there is one and otherwise an
  // ordinary request, so a first visit waits for nothing extra.
  const had = ask(url, { ...init, cache: "force-cache" });
  const again = () => ask(url, { ...init, cache: "no-cache" });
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
