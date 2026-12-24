/**
 * What the page does when the API says "sign in".
 *
 * The site can be closed by a password (app/auth.py). A page load is then
 * redirected to the password page by the server, but a fetch is not: it gets
 * 401 with `{error: "sign in", login: "/password"}` instead, when access
 * runs out under an open tab. The page answers by going to the password page
 * itself, naming where it was so it comes back to the same view. Signing in
 * with Google is a different thing and is never forced (state/mine.ts).
 *
 * With the gate off, which is local work behind Vite, no response looks
 * like this and nothing here runs.
 */

const LOGIN = "/password";
const MARK = "nyceats.signin";
// If the API still says "sign in" this soon after the page went to sign in,
// it did not hold (a blocked cookie, say), and going again would spin between
// here and the password page for as long as the tab is open.
const QUIET_MS = 30_000;

export const SIGN_IN_NEEDED = "You need the site password to see this. Open /password.";
export const SIGN_IN_STUCK = "The site password was not remembered. Check that cookies are allowed, then open /password.";

/** Is this the gate's refusal, and not some route's own 401? */
export function isSignInRefusal(status: number, body: unknown): boolean {
  return status === 401 && typeof body === "object" && body !== null && (body as { error?: unknown }).error === "sign in";
}

/** The sign-in link that returns to `here`. The path the server named is
 *  used only if it is a path on this site. */
export function signInUrl(body: unknown, here: { pathname: string; search: string }): string {
  const named = (body as { login?: unknown } | null)?.login;
  const login = typeof named === "string" && /^\/[^/\\]/.test(named) ? named : LOGIN;
  return `${login}?next=${encodeURIComponent(here.pathname + here.search)}`;
}

export interface SignInEnv {
  now: number;
  here: { pathname: string; search: string };
  /** sessionStorage, or null where there is none; it may throw when blocked. */
  store: Pick<Storage, "getItem" | "setItem"> | null;
  go: (url: string) => void;
}

/** Forgets the last trip. For a page that came back from one without a
 *  sign-in having been tried (restored from the back/forward cache, or the
 *  navigation never happened): the refusal it meets next is not a sign-in
 *  that failed to hold, and must not be held to the quiet period. A fresh
 *  page load keeps the mark, which is the loop this guards against. */
export function clearTrip(store: SignInEnv["store"]): void {
  try {
    store?.setItem(MARK, "0");
  } catch {
    /* blocked: there was no mark to clear */
  }
}

/** Go and sign in, once. False when the page was just there and is back at
 *  the same refusal, so the caller shows an error instead of looping. */
export function sendToSignIn(body: unknown, env: SignInEnv): boolean {
  let last = 0;
  try {
    last = Number(env.store?.getItem(MARK)) || 0;
  } catch {
    /* storage is blocked: the trip is still made, once per page load */
  }
  if (env.now - last < QUIET_MS) return false;
  try {
    env.store?.setItem(MARK, String(env.now));
  } catch {
    /* as above */
  }
  env.go(signInUrl(body, env.here));
  return true;
}

/**
 * The page's trip to the sign-in route, and the requests waiting on it.
 *
 * A request that was told to sign in has nothing to give its caller, and
 * the page is about to be replaced, so it waits instead of failing: the
 * screen keeps its loading state on the way out. But the page is not always
 * replaced for good. A visitor who backs out of the trip gets this same page
 * back from the browser's back/forward cache with every such request still
 * waiting, and a navigation can simply not happen. `back` is for both: it
 * fails everything that was waiting, so each view shows an error it can be
 * retried from, and lets the next refusal start a new trip.
 */
export class Departure {
  private going = false;
  private listeners = new Set<() => void>();
  private waiting = new Set<(reason: Error) => void>();

  get leaving(): boolean {
    return this.going;
  }

  set leaving(on: boolean) {
    if (on === this.going) return;
    this.going = on;
    this.listeners.forEach((l) => l());
  }

  /** For whatever shows the trip (the loading screen): called when `leaving`
   *  changes. Returns the way to stop listening. */
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };

  private timer: ReturnType<typeof setTimeout> | undefined;

  /** Starts a trip, and fails it with `reason` after `ms` if the page is
   *  still here. The timer belongs to this trip: `back` clears it, so a
   *  timer left from an earlier trip cannot fail a later one. */
  leave(ms: number, reason: Error): void {
    clearTimeout(this.timer);
    this.leaving = true;
    this.timer = setTimeout(() => this.back(reason), ms);
  }

  /** Pending until `back`; then rejected with its reason. */
  wait(): Promise<never> {
    return new Promise<never>((_, reject) => this.waiting.add(reject));
  }

  back(reason: Error): void {
    clearTimeout(this.timer);
    this.leaving = false;
    const waiting = [...this.waiting];
    this.waiting.clear();
    waiting.forEach((reject) => reject(reason));
  }
}
