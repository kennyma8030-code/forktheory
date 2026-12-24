// What to do when the server says "too many requests, try again in N
// seconds" (app/ratelimit.py). Apart from the API client so it can be tested
// without a browser (frontend/tests).

/** The longest wait worth sitting out unseen, in seconds. A read is let in
 *  again within a second or two, and a list that takes that long is only
 *  slow; past this the reader is better told, in the server's words. */
export const PATIENCE = 5;

/** The seconds a refusal asks for, or null when it is not one to wait out:
 *  not a 429, no time given, or a longer time than PATIENCE. Only a 429,
 *  because it says nothing was done: a 503 has often cost the database a
 *  full timeout already, and asking again at once would cost it another. */
export function waitFor(status: number, retryAfter: string | null): number | null {
  if (status !== 429 || retryAfter === null || !/^\d+$/.test(retryAfter.trim())) return null;
  const seconds = Number(retryAfter);
  return seconds <= PATIENCE ? seconds : null;
}

/** Waits, or rejects as fetch does the moment `signal` aborts. */
export function pause(ms: number, signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve, reject) => {
    const gone = () => {
      clearTimeout(timer);
      reject(signal?.reason ?? new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", gone);
      resolve();
    }, ms);
    if (signal?.aborted) gone();
    else signal?.addEventListener("abort", gone, { once: true });
  });
}

/** `ask`, and once more after the wait if it was refused for a short one.
 *  Once: a second refusal means this page really is asking for too much,
 *  and is passed on as it is. */
export async function patiently(
  ask: () => Promise<Response>, signal?: AbortSignal | null, wait: typeof pause = pause,
): Promise<Response> {
  const res = await ask();
  const seconds = waitFor(res.status, res.headers.get("Retry-After"));
  if (seconds === null) return res;
  await wait(seconds * 1000, signal);
  return ask();
}
