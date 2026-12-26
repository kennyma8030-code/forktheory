// A reader's settings: what survives a reload, and what they change about
// opening a city. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_SETTINGS, SETTINGS_KEY, arrival, arriving, enters, levelPercent, loadSettings, returning, saveSettings, opened } from "../src/lib/settings.ts";
import { HOME_ROUTE, applyPatch, parseRoute, type Route } from "../src/state/route.ts";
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
  const mine = { homeCity: "austinfood", sort: "gems" as const, price: "$$" as const, needs: ["food" as const, "wait" as const], goods: ["date" as const], hideVisited: true, myRatingsOnMap: true, snow: false };
  saveSettings(store, mine);
  assert.deepEqual(loadSettings(store), mine);
  store.setItem(SETTINGS_KEY, JSON.stringify({ ...mine, sort: "trending", hideVisited: "yes" }));
  assert.deepEqual(loadSettings(store), { ...mine, sort: DEFAULT_SETTINGS.sort, hideVisited: false });
  store.setItem(SETTINGS_KEY, JSON.stringify({ ...mine, price: "cheap", needs: ["wait", "parking", "food"], goods: "date" }));
  assert.deepEqual(loadSettings(store), { ...mine, price: "", goods: [] });
  // Kept before there was snow: it falls until it is switched off.
  store.setItem(SETTINGS_KEY, JSON.stringify({ ...mine, snow: undefined }));
  assert.equal(loadSettings(store).snow, true);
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

test("a city opens with the filters a reader prefers, and what a move names wins", () => {
  const set = { ...DEFAULT_SETTINGS, price: "$$" as const, needs: ["value" as const], goods: ["drinks" as const] };
  const r = opened(parseRoute(""), set);
  assert.deepEqual([r.price, r.needs, r.goods, r.sort], ["$$", ["value"], ["drinks"], "talked"]);
  assert.equal(applyPatch(HOME_ROUTE, arriving({ city: "austinfood", price: "$" }, set, false)).price, "$");
  // A link opens what it says, and nothing the reader would have to notice.
  assert.equal(opened(parseRoute("?subreddit=FoodNYC"), set).price, "");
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

test("the side bar's stops arrive from the profile, on the page they name", () => {
  const set = { ...DEFAULT_SETTINGS, sort: "gems" as const, hideVisited: true };
  const profile: Route = { ...HOME_ROUTE, screen: "profile", city: "austinfood" };
  const to = (patch: Partial<Route>) => {
    assert.equal(enters(profile, { screen: "city", ...patch }), true);
    const r = applyPatch(profile, arriving({ screen: "city", ...patch }, set, true));
    return [r.screen, r.city, r.sort, r.mine, r.page, r.q];
  };
  assert.deepEqual(to({ page: "", q: "", ask: "", mine: "" }), ["city", "austinfood", "gems", "hide", "", ""]);
  assert.deepEqual(to({ page: "trending" }), ["city", "austinfood", "gems", "hide", "trending", ""]);
  assert.deepEqual(to({ mine: "want" }), ["city", "austinfood", "gems", "want", "", ""]);
  assert.deepEqual(to({ q: "ramen" }), ["city", "austinfood", "gems", "hide", "", "ramen"]);
  assert.equal(enters(profile, { screen: "profile", profile: "settings" }), false);
});

test("visited places stay left out after a look at the reader's own list", () => {
  const nyc: Route = { ...HOME_ROUTE, screen: "city" };
  const wishlist: Route = { ...nyc, mine: "want" };
  const explore = { screen: "city" as const, page: "" as const, q: "", ask: "", mine: "" as const, place: null };
  assert.equal(applyPatch(wishlist, returning(wishlist, explore, true)).mine, "hide");
  assert.equal(applyPatch(wishlist, returning(wishlist, explore, false)).mine, "");
  // By way of a search made from the list, too.
  const searched = applyPatch(wishlist, returning(wishlist, { q: "ramen" }, true));
  assert.equal(searched.mine, "");
  assert.equal(applyPatch(searched, returning(searched, { q: "" }, true)).mine, "hide");
  // Turning it off on the ranking itself is not undone.
  const hiding: Route = { ...nyc, mine: "hide" };
  assert.equal(applyPatch(hiding, returning(hiding, { mine: "" }, true)).mine, "");
});

test("a level is a percent a pin can be coloured by, better levels higher", () => {
  const all = [-2, -1, 0, 1, 2].map(levelPercent);
  assert.deepEqual(all, [...all].sort((a, b) => a - b));
  assert.equal(levelPercent(2), 100);
});

test("the bare address is the home city, opened as the settings say", () => {
  const set = { ...DEFAULT_SETTINGS, homeCity: "austinfood", sort: "gems" as const };
  const r = opened(parseRoute("?dev=1"), set);
  assert.deepEqual([r.screen, r.city, r.sort, r.mine, r.dev], ["city", "austinfood", "gems", "", true]);
  assert.equal(opened(parseRoute(""), DEFAULT_SETTINGS).sort, "talked");
  // A link says where it goes by itself.
  const link = parseRoute("?subreddit=FoodNYC&sort=taste");
  assert.equal(opened(link, set), link);
});

test("the ranking kept from before the default changed was never a choice", () => {
  const old = (kept: object) => loadSettings({ getItem: () => JSON.stringify(kept), setItem: () => undefined });
  assert.equal(old({ homeCity: "FoodNYC", sort: "loved", hideVisited: true }).sort, "talked");
  assert.equal(old({ homeCity: "FoodNYC", sort: "gems" }).sort, "gems");
  assert.equal(old({ sort: "loved", snow: true }).sort, "loved");
});
