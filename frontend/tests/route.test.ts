// Where a link opens, and what a change of sort, filter or city does to the
// rest of the route. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { applyPatch, filterCount, formatRoute, HOME_ROUTE, ledgerFilters, parseRoute, type Route } from "../src/state/route.ts";

const nyc: Route = { ...HOME_ROUTE, screen: "city" };
const only = (r: Route, ...keys: (keyof Route)[]) => keys.map((k) => r[k]);

test("a bare link is the landing page, and a city link names its subreddit", () => {
  assert.equal(parseRoute("").screen, "home");
  assert.equal(formatRoute(HOME_ROUTE), "");
  assert.equal(formatRoute(nyc), "?subreddit=FoodNYC");
  assert.deepEqual(parseRoute("?subreddit=FoodNYC"), nyc);
  assert.equal(parseRoute("?subreddit=austinfood").city, "austinfood");
});

test("a route survives the URL", () => {
  const r: Route = {
    ...nyc, city: "FoodLosAngeles", sort: "talked", window: 30, topic: "birria tacos", cuisine: "Mexican",
    borough: "Los Angeles", needs: ["value"], flaws: ["wait"], place: "sonoratown", dev: true,
  };
  assert.deepEqual(parseRoute(formatRoute(r)), r);
  for (const other of [
    { ...nyc, sort: "wait", hood: "Greenwich Village", needs: ["value", "service"], mine: "hide" },
    { ...nyc, sort: "loved", price: "$$", openNow: true, goods: ["drinks", "date"] },
    { ...nyc, page: "trending", place: "raku" },
    { ...nyc, page: "ask", ask: "where for a birthday?" },
    { ...nyc, mine: "been" },
    { ...HOME_ROUTE, screen: "profile", profile: "visited", city: "austinfood" },
  ] as Route[]) assert.deepEqual(parseRoute(formatRoute(other)), other, formatRoute(other));
});

test("links from the old interface still open New York", () => {
  assert.deepEqual(parseRoute("?r=katzs%20delicatessen"), { ...nyc, place: "katzs delicatessen" });
  assert.equal(parseRoute("?category=top&window=30").sort, "talked");
  assert.equal(parseRoute("?category=top&window=30").window, 30);
  assert.equal(parseRoute("?view=boards&board=gems").sort, "gems");
  // Trending is gone; a link to it opens the city on its usual list.
  assert.equal(parseRoute("?category=trending").sort, "talked");
  assert.equal(parseRoute("?subreddit=FoodNYC&sort=trending").sort, "talked");
  // The period in such a link was Trending's, so it goes with it.
  assert.deepEqual(parseRoute("?subreddit=FoodNYC&sort=trending&window=7"), nyc);
  assert.equal(parseRoute("?category=trending&window=7").window, null);
  assert.equal(parseRoute("?category=top&window=7").window, 7);
  // A topic with no sort named lands on a list that can apply it.
  assert.equal(parseRoute("?topic=omakase").sort, "talked");
  assert.equal(parseRoute("?topic=omakase").topic, "omakase");
});

test("a topic or a complaint moves a rating board to a list that can filter by it", () => {
  const topic = applyPatch(nyc, { topic: " omakase " });
  assert.equal(topic.sort, "talked");
  assert.equal(topic.topic, "omakase");
  assert.equal(applyPatch(nyc, { flaws: ["wait"] }).sort, "talked");
  assert.equal(applyPatch({ ...nyc, sort: "talked" }, { flaws: ["wait"] }).sort, "talked");
});

test("a cuisine, an area and what a place is good for filter every list, so the sort stays", () => {
  for (const patch of [{ cuisine: "Thai" }, { borough: "Queens" }, { hood: "Astoria" }, { needs: ["value"] }, { price: "$" }, { openNow: true }, { goods: ["date"] }] as Partial<Route>[]) {
    assert.equal(applyPatch({ ...nyc, sort: "gems" }, patch).sort, "gems", JSON.stringify(patch));
  }
  assert.equal(parseRoute("?subreddit=FoodNYC&sort=taste&need=value").sort, "taste");
});

test("choosing a rating board drops the filters it cannot apply", () => {
  const from: Route = { ...nyc, sort: "talked", topic: "omakase", flaws: ["wait"], needs: ["value"], cuisine: "Japanese", window: 30 };
  const to = applyPatch(from, { sort: "loved" });
  assert.deepEqual([to.sort, to.topic, to.flaws, to.needs, to.cuisine, to.window], ["loved", "", [], ["value"], "Japanese", null]);
});

test("a neighborhood and a borough are one choice: either ends the other", () => {
  assert.deepEqual(only(applyPatch({ ...nyc, borough: "Queens" }, { hood: "Astoria" }), "borough", "hood"), ["", "Astoria"]);
  assert.deepEqual(only(applyPatch({ ...nyc, hood: "Astoria" }, { borough: "Queens" }), "borough", "hood"), ["Queens", ""]);
  const both = parseRoute("?subreddit=FoodNYC&borough=Queens&hood=Astoria");
  assert.deepEqual([both.borough, both.hood], ["", "Astoria"]);
  // And so one filter, however it was chosen.
  assert.equal(filterCount({ ...nyc, hood: "Astoria", needs: ["value"] }), 2);
  assert.equal(filterCount(applyPatch({ ...nyc, hood: "Astoria" }, { hood: "", borough: "" })), 0);
});

test("an aspect is wanted or complained of, never both", () => {
  const r = applyPatch({ ...nyc, sort: "talked", needs: ["value", "wait"] }, { flaws: ["value"] });
  assert.deepEqual(r.needs, ["wait"]);
  assert.deepEqual(r.flaws, ["value"]);
});

test("another city starts clean, and going home forgets the city", () => {
  const from: Route = { ...nyc, sort: "talked", cuisine: "Thai", place: "raku", dev: true };
  assert.deepEqual(applyPatch(from, { city: "austinfood" }), { ...nyc, city: "austinfood", dev: true });
  assert.deepEqual(applyPatch(from, { screen: "home" }), { ...HOME_ROUTE, dev: true });
  // From the landing page straight onto a place or a topic.
  assert.deepEqual(applyPatch(HOME_ROUTE, { city: "FoodNYC", place: "raku" }), { ...nyc, place: "raku" });
  assert.equal(applyPatch(HOME_ROUTE, { city: "FoodNYC", topic: "ramen" }).sort, "talked");
});

test("a search is in the link, outlasts a restaurant and ends with a sort or filter", () => {
  const searched = applyPatch(nyc, { q: " date night " });
  assert.equal(searched.q, "date night");
  assert.deepEqual(parseRoute(formatRoute(searched)), searched);
  assert.equal(parseRoute("?q=ramen").screen, "city");
  assert.equal(applyPatch(searched, { place: "raku" }).q, "date night");
  assert.equal(applyPatch(applyPatch(searched, { place: "raku" }), { place: null }).q, "date night");
  assert.equal(applyPatch(searched, { sort: "gems" }).q, "");
  assert.equal(applyPatch(searched, { cuisine: "Thai" }).q, "");
  assert.equal(applyPatch(HOME_ROUTE, { city: "austinfood", q: "tacos" }).q, "tacos");
  assert.equal(applyPatch(searched, { city: "austinfood" }).q, "");
});

test("a page takes the ranking's place, over the sort and filters it comes back to", () => {
  const from: Route = { ...nyc, sort: "gems", cuisine: "Thai" };
  const trending = applyPatch(from, { page: "trending" });
  assert.deepEqual(trending, { ...from, page: "trending" });
  assert.deepEqual(applyPatch(trending, { page: "" }), from);
  // A restaurant opens over it and closes back onto it.
  assert.equal(applyPatch(applyPatch(trending, { place: "raku" }), { place: null }).page, "trending");
  // A sort or a filter is the ranking's, so choosing one goes back to it.
  assert.equal(applyPatch(trending, { sort: "loved" }).page, "");
  assert.equal(applyPatch(trending, { hood: "Astoria" }).page, "");
});

test("a page, a search and a list of the reader's own each end the others", () => {
  assert.deepEqual(only(applyPatch({ ...nyc, q: "ramen" }, { page: "trending" }), "page", "q"), ["trending", ""]);
  assert.deepEqual(only(applyPatch({ ...nyc, page: "trending" }, { q: "ramen" }), "page", "q"), ["", "ramen"]);
  assert.deepEqual(only(applyPatch({ ...nyc, page: "trending" }, { mine: "been" }), "page", "mine"), ["", "been"]);
  assert.deepEqual(only(applyPatch({ ...nyc, mine: "been" }, { page: "trending" }), "page", "mine"), ["trending", ""]);
  // Leaving out where they have been is a filter, and outlasts the page.
  assert.equal(applyPatch({ ...nyc, mine: "hide" }, { page: "trending" }).mine, "hide");
  // A link naming two opens one.
  assert.deepEqual(only(parseRoute("?q=ramen&page=trending"), "page", "q"), ["", "ramen"]);
  assert.deepEqual(only(parseRoute("?page=trending&mine=been"), "page", "mine"), ["trending", ""]);
  assert.equal(parseRoute("?page=elsewhere").page, "");
});

test("a question is always on the Ask page, and leaving the page leaves the question", () => {
  assert.equal(parseRoute("?ask=where+for+a+birthday").page, "ask");
  assert.equal(parseRoute("?ask=where+for+a+birthday&page=trending").page, "ask");
  const asked = applyPatch({ ...nyc, q: "ramen" }, { ask: " where for a birthday " });
  assert.deepEqual([asked.page, asked.ask, asked.q], ["ask", "where for a birthday", ""]);
  assert.equal(applyPatch(HOME_ROUTE, { city: "austinfood", ask: "tacos?" }).page, "ask");
  assert.equal(applyPatch(asked, { place: "raku" }).ask, asked.ask);
  // Another page, or none, ends it, and so does taking the question away.
  assert.deepEqual(only(applyPatch(asked, { page: "trending" }), "page", "ask"), ["trending", ""]);
  assert.deepEqual(only(applyPatch(asked, { page: "" }), "page", "ask"), ["", ""]);
  assert.equal(applyPatch(asked, { page: "ask" }).ask, asked.ask);
  assert.deepEqual(only(applyPatch(asked, { page: "ask", ask: "" }), "page", "ask"), ["", ""]);
  // Ask once had a page of its own with nothing asked on it.
  assert.equal(parseRoute("?page=ask").page, "");
});

test("a page belongs to a city: another city opens on its ranking, and the profile on none", () => {
  const on: Route = { ...nyc, page: "trending" };
  assert.equal(applyPatch(on, { city: "austinfood" }).page, "");
  assert.equal(applyPatch(on, { city: "austinfood", page: "trending" }).page, "trending");
  assert.deepEqual(applyPatch(on, { screen: "profile", profile: "settings" }), { ...HOME_ROUTE, screen: "profile", profile: "settings" });
});

test("the ledger is asked for exactly what the route says", () => {
  const f = ledgerFilters({ ...nyc, sort: "talked", topic: "ramen", hood: "Astoria", price: "$$", openNow: true, goods: ["date"], needs: ["value"] }, 7);
  assert.deepEqual(f, { algo: "v1", topic: "ramen", category: "top", window: 7, cuisine: "", borough: "", hood: "Astoria", price: "$$", openNow: true, goods: ["date"], needs: ["value"], flaws: [] });
  assert.equal(ledgerFilters({ ...nyc, sort: "talked" }, 365).category, "top");
});

test("a price nobody has and a use nobody named are no filter", () => {
  const r = parseRoute("?subreddit=FoodNYC&price=cheap&open=yes&good=lunch&good=date&good=date");
  assert.deepEqual([r.price, r.openNow, r.goods, filterCount(r)], ["", false, ["date"], 1]);
  assert.equal(filterCount({ ...nyc, price: "$", openNow: true, goods: ["date", "drinks"] }), 4);
});
