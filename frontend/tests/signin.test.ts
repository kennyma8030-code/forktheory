// The API saying "sign in" sends the page to the sign-in route once, and
// not round and round. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { Departure, clearTrip, isSignInRefusal, sendToSignIn, signInUrl, type SignInEnv } from "../src/lib/signin.ts";

const refusal = { error: "sign in", login: "/password" };
const here = { pathname: "/", search: "?subreddit=FoodNYC&place=katzs delicatessen" };

function env(now: number, kept = new Map<string, string>(), store?: SignInEnv["store"]) {
  const went: string[] = [];
  const memory = {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
  };
  const e: SignInEnv = { now, here, store: store === undefined ? memory : store, go: (url) => void went.push(url) };
  return { went, kept, e };
}

test("the trip can be watched: listeners hear it begin and come back, and only when it changes", () => {
  const trip = new Departure();
  let heard = 0;
  const stop = trip.subscribe(() => heard++);
  trip.leaving = true;
  trip.leaving = true;
  assert.equal(heard, 1);
  trip.back(new Error("back"));
  assert.equal(trip.leaving, false);
  assert.equal(heard, 2);
  stop();
  trip.leaving = true;
  assert.equal(heard, 2);
});

test("only the gate's own 401 counts as a refusal to sign in", () => {
  assert.equal(isSignInRefusal(401, refusal), true);
  assert.equal(isSignInRefusal(401, { detail: "bad or missing X-Admin-Token" }), false);
  assert.equal(isSignInRefusal(401, null), false);
  assert.equal(isSignInRefusal(401, "sign in"), false);
  assert.equal(isSignInRefusal(403, refusal), false);
  assert.equal(isSignInRefusal(200, refusal), false);
});

test("the sign-in link comes back to the view that was open", () => {
  assert.equal(signInUrl(refusal, here), "/password?next=%2F%3Fsubreddit%3DFoodNYC%26place%3Dkatzs%20delicatessen");
  assert.equal(signInUrl(refusal, { pathname: "/", search: "" }), "/password?next=%2F");
});

test("a login path that is not on this site is not followed", () => {
  for (const login of ["//evil.com", "https://evil.com/password", "/\\evil.com", "", 7, undefined]) {
    assert.equal(signInUrl({ error: "sign in", login }, { pathname: "/", search: "" }), "/password?next=%2F");
  }
});

test("the page goes to sign in once, and not again while that is fresh", () => {
  const first = env(1_000_000);
  assert.equal(sendToSignIn(refusal, first.e), true);
  assert.deepEqual(first.went, [signInUrl(refusal, here)]);
  // Back from Google two seconds later and still refused: stop.
  const back = env(1_002_000, first.kept);
  assert.equal(sendToSignIn(refusal, back.e), false);
  assert.deepEqual(back.went, []);
  // A session that runs out later in the same tab signs in again.
  const later = env(1_000_000 + 8 * 86_400_000, first.kept);
  assert.equal(sendToSignIn(refusal, later.e), true);
  assert.equal(later.went.length, 1);
});

test("coming back from a trip without signing in lets the next refusal go again at once", () => {
  const first = env(1_000_000);
  assert.equal(sendToSignIn(refusal, first.e), true);
  // The page is restored from the back/forward cache a moment later.
  clearTrip(first.e.store);
  const retry = env(1_002_000, first.kept);
  assert.equal(sendToSignIn(refusal, retry.e), true);
  assert.equal(retry.went.length, 1);
  // The loop guard still holds for a fresh page load right after a trip that
  // was refused again: nothing cleared the mark.
  const loaded = env(1_003_000, retry.kept);
  assert.equal(sendToSignIn(refusal, loaded.e), false);
  // Blocked storage is not an error here.
  clearTrip(null);
  clearTrip({ getItem: () => null, setItem: () => { throw new Error("denied"); } });
});

test("a leave timer from an earlier trip cannot fail a later one", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const trip = new Departure();
  trip.leave(20_000, new Error("first"));
  const first = trip.wait().catch((e: Error) => e.message);
  // The page is restored from the cache before the timer fires: that ends trip 1.
  trip.back(new Error("restored"));
  assert.equal(await first, "restored");
  t.mock.timers.tick(10_000);
  trip.leave(20_000, new Error("second"));
  let failed: string | null = null;
  trip.wait().catch((e: Error) => { failed = e.message; });
  // Past trip 1's deadline but not trip 2's.
  t.mock.timers.tick(12_000);
  await Promise.resolve();
  assert.equal(failed, null);
  assert.equal(trip.leaving, true);
  t.mock.timers.tick(8_000);
  await Promise.resolve();
  assert.equal(failed, "second");
  assert.equal(trip.leaving, false);
});

test("blocked or missing storage does not stop the first trip", () => {
  const blocked = env(5_000_000, undefined, {
    getItem: () => { throw new Error("denied"); },
    setItem: () => { throw new Error("denied"); },
  });
  assert.equal(sendToSignIn(refusal, blocked.e), true);
  assert.equal(blocked.went.length, 1);
  const none = env(5_000_000, undefined, null);
  assert.equal(sendToSignIn(refusal, none.e), true);
});

test("requests waiting on a trip fail when the page comes back, and a new trip can start", async () => {
  const trip = new Departure();
  trip.leaving = true;
  const settled: string[] = [];
  const waiting = [trip.wait(), trip.wait()].map((p) => p.catch((e: Error) => void settled.push(e.message)));
  // Still waiting: nothing has settled them, however long the page sits.
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(settled, []);
  // Restored from the back/forward cache after backing out of Google.
  trip.back(new Error("sign in"));
  await Promise.all(waiting);
  assert.deepEqual(settled, ["sign in", "sign in"]);
  assert.equal(trip.leaving, false);
  // Coming back twice fails nothing twice, and a later wait is a new one.
  trip.back(new Error("again"));
  assert.deepEqual(settled, ["sign in", "sign in"]);
  const next = trip.wait().catch((e: Error) => e.message);
  trip.back(new Error("later"));
  assert.equal(await next, "later");
});
