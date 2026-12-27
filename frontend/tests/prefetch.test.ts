// The order cities' rankings are read ahead in, without a browser. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { Purse, Prefetcher, mayPrefetch, nextCity } from "../src/lib/prefetch.ts";

const CITIES = ["FoodNYC", "FoodLosAngeles", "FoodChicago"];

test("the highlighted city goes first, then the rest in list order", () => {
  assert.equal(nextCity(CITIES, "FoodChicago", new Set()), "FoodChicago");
  assert.equal(nextCity(CITIES, "FoodChicago", new Set(["FoodChicago"])), "FoodNYC");
  assert.equal(nextCity(CITIES, null, new Set(["FoodNYC"])), "FoodLosAngeles");
  assert.equal(nextCity(CITIES, "FoodNYC", new Set(CITIES)), null);
});

test("a highlight with no board is not read", () => {
  assert.equal(nextCity(CITIES, "FoodDenver", new Set()), "FoodNYC");
});

test("a visitor who asked to save data is not read ahead for", () => {
  assert.equal(mayPrefetch({ saveData: true }), false);
  assert.equal(mayPrefetch({ saveData: false }), true);
  assert.equal(mayPrefetch(undefined), true);
});

// A reader whose requests are answered by hand, to see what is in flight.
function reader() {
  const asked: string[] = [];
  const open = new Map<string, { ok: () => void; fail: () => void }>();
  const p = new Prefetcher((city) => {
    asked.push(city);
    return new Promise<void>((ok, fail) => open.set(city, { ok, fail: () => fail(new Error("500")) }));
  });
  const tick = () => new Promise((r) => setTimeout(r, 0));
  return { asked, open, p, tick };
}

test("one request at a time, the highlighted city first", async () => {
  const { asked, open, p, tick } = reader();
  p.update({ cities: CITIES, active: "FoodLosAngeles", on: true });
  await tick();
  assert.deepEqual(asked, ["FoodLosAngeles"]);
  // Nothing starts while one is out, however often it is nudged.
  p.update({ active: "FoodLosAngeles" });
  await tick();
  assert.deepEqual(asked, ["FoodLosAngeles"]);
  open.get("FoodLosAngeles")!.ok();
  await tick();
  assert.deepEqual(asked, ["FoodLosAngeles", "FoodNYC"]);
});

test("a highlight that changes goes next, not last", async () => {
  const { asked, open, p, tick } = reader();
  p.update({ cities: CITIES, active: "FoodNYC", on: true });
  p.update({ active: "FoodChicago" });
  open.get("FoodNYC")!.ok();
  await tick();
  assert.deepEqual(asked, ["FoodNYC", "FoodChicago"]);
});

test("a failure is silent, moves on, and is not tried again", async () => {
  const { asked, open, p, tick } = reader();
  p.update({ cities: CITIES, active: "FoodNYC", on: true });
  open.get("FoodNYC")!.fail();
  await tick();
  open.get("FoodLosAngeles")!.ok();
  await tick();
  open.get("FoodChicago")!.ok();
  await tick();
  assert.deepEqual(asked, ["FoodNYC", "FoodLosAngeles", "FoodChicago"]);
  // Highlighting the failed city again does not send it round once more.
  p.update({ active: "FoodNYC" });
  await tick();
  assert.equal(asked.length, 3);
});

test("a throw before a promise exists is silent too", async () => {
  const asked: string[] = [];
  const p = new Prefetcher((city) => {
    asked.push(city);
    throw new Error("boom");
  });
  p.update({ cities: ["a", "b"], active: "a", on: true });
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(asked, ["a", "b"]);
});

test("leaving stops new reads, lets the one in flight finish, and returning carries on", async () => {
  const { asked, open, p, tick } = reader();
  p.update({ cities: CITIES, active: "FoodNYC", on: true });
  p.update({ on: false });
  open.get("FoodNYC")!.ok();
  await tick();
  assert.deepEqual(asked, ["FoodNYC"]);
  p.update({ on: true });
  await tick();
  assert.deepEqual(asked, ["FoodNYC", "FoodLosAngeles"]);
});

test("nothing is read before the cities are known or while it is off", async () => {
  const { asked, p, tick } = reader();
  p.update({ cities: [], active: "FoodNYC", on: true });
  await tick();
  p.update({ cities: CITIES, on: false });
  await tick();
  assert.deepEqual(asked, []);
});

test("a pointer drawn down a long menu spends its own purse and no more", () => {
  let now = 0;
  const purse = new Purse(20, 0.5, () => now);
  let read = 0;
  for (let i = 0; i < 60; i++, now += 160) if (purse.take(2)) read += 2;
  // Ten seconds of it: well under the 60 a caller may ask for at once.
  assert.ok(read >= 20 && read <= 26, String(read));
  now += 60_000;
  assert.ok(purse.take(20));
  assert.ok(!purse.take());
});
