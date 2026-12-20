// A reader's settings: what survives a reload, and what they change about
// opening a city. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_SETTINGS, SETTINGS_KEY, arrival, enters, levelPercent, loadSettings, saveSettings } from "../src/lib/settings.ts";
import { HOME_ROUTE, applyPatch, type Route } from "../src/state/route.ts";
import type { ThemeStore } from "../src/lib/theme.ts";

const memory = (): ThemeStore & { kept: Map<string, string> } => {
  const kept = new Map<string, string>();
  return { kept, getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => void kept.set(k, v) };
};
const broken: ThemeStore = {
  getItem: () => { throw new Error("SecurityError"); },
  setItem: () => { throw new Error("QuotaExceededError"); },
};

test("nothing kept, or storage that throws, is the defaults", () => {
  assert.deepEqual(loadSettings(memory()), DEFAULT_SETTINGS);
  assert.deepEqual(loadSettings(null), DEFAULT_SETTINGS);
  assert.deepEqual(loadSettings(broken), DEFAULT_SETTINGS);
  assert.doesNotThrow(() => saveSettings(broken, DEFAULT_SETTINGS));
});

test("what is saved is what the next load reads, and a bad value is only its own default", () => {
  const store = memory();
  const mine = { homeCity: "austinfood", sort: "gems" as const, hideVisited: true, myRatingsOnMap: true };
  saveSettings(store, mine);
  assert.deepEqual(loadSettings(store), mine);
  store.setItem(SETTINGS_KEY, JSON.stringify({ ...mine, sort: "trending", hideVisited: "yes" }));
  assert.deepEqual(loadSettings(store), { ...mine, sort: DEFAULT_SETTINGS.sort, hideVisited: false });
  store.setItem(SETTINGS_KEY, "not json");
  assert.deepEqual(loadSettings(store), DEFAULT_SETTINGS);
});

test("arriving in a city takes the reader's ranking, and hides visited places only for someone signed in", () => {
  const set = { ...DEFAULT_SETTINGS, sort: "talked" as const, hideVisited: true };
  assert.deepEqual(arrival(set, true), { sort: "talked", mine: "hide" });
  assert.deepEqual(arrival(set, false), { sort: "talked" });
  const opened = applyPatch(HOME_ROUTE, { ...arrival(set, true), city: "austinfood" });
  assert.deepEqual([opened.screen, opened.sort, opened.mine], ["city", "talked", "hide"]);
  // What the move itself names wins: a card for one ranking opens that ranking.
  assert.equal(applyPatch(HOME_ROUTE, { ...arrival(set, true), city: "austinfood", sort: "gems" }).sort, "gems");
});

test("only a move into a city is an arrival", () => {
  const nyc: Route = { ...HOME_ROUTE, screen: "city" };
  assert.equal(enters(HOME_ROUTE, { city: nyc.city }), true);
  assert.equal(enters({ ...HOME_ROUTE, screen: "profile" }, { city: nyc.city, place: "cellos" }), true);
  assert.equal(enters(nyc, { city: "austinfood" }), true);
  assert.equal(enters(nyc, { city: nyc.city }), false);
  assert.equal(enters(nyc, { sort: "gems" }), false);
  assert.equal(enters(nyc, { place: "cellos" }), false);
});

test("a level is a percent a pin can be coloured by, better levels higher", () => {
  const all = [-2, -1, 0, 1, 2].map(levelPercent);
  assert.deepEqual(all, [...all].sort((a, b) => a - b));
  assert.equal(levelPercent(2), 100);
});
