// The rules for a reader's own places, without a browser. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { NO_RATINGS, asKept, dayShort, hiddenKeys, inOrder, isoDay, keptAs, keptDay, levelLabel, levelStep, monthWords, saysMore, withChanges, withStatus, withVisit } from "../src/lib/mine.ts";
import { HOME_ROUTE, applyPatch, formatRoute, parseRoute, type Route } from "../src/state/route.ts";
import type { MyPlace } from "../src/api/types.ts";

const place = (over: Partial<MyPlace>): MyPlace => ({
  entity_key: "cellos", name: "Cellos", cuisine: "Pizza", location: null, pct: 84, on_board: true,
  status: "been", visited_on: "2026-11-02", ratings: { ...NO_RATINGS, overall: 2 }, note: null,
  created_at: "2026-11-01T00:00:00Z", updated_at: "2026-11-03T00:00:00Z", ...over,
});
const nyc: Route = { ...HOME_ROUTE, screen: "city" };

test("a level has a word, and no level has none", () => {
  assert.deepEqual([-2, 0, 2].map(levelLabel), ["Awful", "Fine", "Great"]);
  assert.equal(levelLabel(null), null);
});

test("a day is the reader's calendar day", () => {
  assert.equal(isoDay(new Date(2026, 10, 2, 23, 30)), "2026-11-02");
});

test("been for the first time is dated today; been again keeps its day and rating", () => {
  assert.deepEqual(withStatus(null, "been", "2026-12-07"), { status: "been", visited_on: "2026-12-07", ratings: NO_RATINGS, note: null });
  assert.deepEqual(withStatus(place({ status: "want", visited_on: null, ratings: NO_RATINGS }), "been", "2026-12-07").visited_on, "2026-12-07");
  const again = withStatus(place({}), "been", "2026-12-07");
  assert.deepEqual([again.visited_on, again.ratings.overall], ["2026-11-02", 2]);
});

test("want to go has no visit and no rating", () => {
  assert.deepEqual(withStatus(place({}), "want", "2026-12-07"), { status: "want", visited_on: null, ratings: NO_RATINGS, note: null });
});

test("a change shows at once, the changed place first, and only once", () => {
  const base = { name: "Katz's", cuisine: "Deli", location: null, pct: 91 };
  const list = keptAs([place({})], "katzs", { status: "want", visited_on: null, ratings: NO_RATINGS }, base);
  assert.deepEqual(list.map((p) => [p.entity_key, p.status, p.name]), [["katzs", "want", "Katz's"], ["cellos", "been", "Cellos"]]);
  const moved = keptAs(list, "cellos", { status: "want", visited_on: null, ratings: NO_RATINGS }, { ...base, name: "ignored" });
  // A place already kept keeps the name the API gave it.
  assert.deepEqual(moved.map((p) => [p.entity_key, p.name]), [["cellos", "Cellos"], ["katzs", "Katz's"]]);
});

test("only where the reader has been is left out, and only when they ask", () => {
  const places = [place({}), place({ entity_key: "katzs", status: "want" })];
  assert.deepEqual([...hiddenKeys("hide", places)], ["cellos"]);
  assert.equal(hiddenKeys("", places).size, 0);
  assert.equal(hiddenKeys("been", places).size, 0);
});

test("the reader's view of the list is in the link, and an unknown one is none", () => {
  for (const mine of ["hide", "been", "want"] as const) {
    const r: Route = { ...nyc, mine };
    assert.deepEqual(parseRoute(formatRoute(r)), r);
  }
  assert.deepEqual(parseRoute("?subreddit=FoodNYC&mine=everything"), nyc);
  assert.equal(parseRoute("?mine=been").screen, "city");
  // Both stand where the ranking would: the search wins.
  assert.deepEqual([parseRoute("?q=ramen&mine=been").mine, parseRoute("?q=ramen&mine=hide").mine], ["", "hide"]);
});

test("the reader's own list, a search and the ranking each end the others", () => {
  const listed = applyPatch({ ...nyc, q: "ramen" }, { mine: "been" });
  assert.deepEqual([listed.mine, listed.q], ["been", ""]);
  assert.equal(applyPatch(listed, { q: "tacos" }).mine, "");
  assert.equal(applyPatch(listed, { sort: "gems" }).mine, "");
  assert.equal(applyPatch(listed, { cuisine: "Thai" }).mine, "");
  // Opening and closing a restaurant from the list leaves the list.
  assert.equal(applyPatch(listed, { place: "cellos" }).mine, "been");
  assert.equal(applyPatch(applyPatch(listed, { place: "cellos" }), { place: null }).mine, "been");
});

test("leaving out where the reader has been outlasts sorts, filters and searches, but not the city", () => {
  const hiding = applyPatch(nyc, { mine: "hide" });
  assert.equal(applyPatch(hiding, { sort: "gems" }).mine, "hide");
  assert.equal(applyPatch(hiding, { q: "tacos" }).mine, "hide");
  assert.equal(applyPatch(hiding, { city: "austinfood" }).mine, "");
});

test("a rating is so many dots of five, and nothing rated is none", () => {
  assert.deepEqual([2, 1, 0, -1, -2].map((l) => levelStep(l)?.n), [5, 4, 3, 2, 1]);
  assert.deepEqual([2, 1, 0, -1, -2].map((l) => levelStep(l)?.tone), ["great", "good", "fine", "poor", "awful"]);
  assert.equal(levelStep(null), null);
  // Red to green, each step further round than the last.
  const hues = [-2, -1, 0, 1, 2].map((l) => levelStep(l)?.hue ?? -1);
  assert.deepEqual(hues, [...hues].sort((a, b) => a - b));
});

test("an account dates from a month", () => {
  assert.equal(monthWords(new Date(2026, 11, 7, 12).toISOString()), "December 2026");
  assert.equal(monthWords(null), null);
  assert.equal(monthWords("whenever"), null);
});

test("a place moved between lists keeps the day it was added", () => {
  const moved = keptAs([place({})], "cellos", withStatus(place({}), "want", "2026-12-07"), place({}));
  assert.equal(moved[0].created_at, "2026-11-01T00:00:00Z");
});

test("the profile page has a link of its own, and leaving it starts clean", () => {
  const profile = parseRoute("?profile=1");
  assert.equal(profile.screen, "profile");
  assert.equal(profile.profile, "account");
  assert.equal(formatRoute(profile), "?profile=1");
  assert.equal(applyPatch(HOME_ROUTE, { screen: "profile" }).screen, "profile");
  // Each of its four pages is a link too; a page nobody has opens the first.
  const settings = parseRoute("?profile=settings");
  assert.equal(settings.profile, "settings");
  assert.equal(formatRoute(settings), "?profile=settings");
  assert.equal(formatRoute(parseRoute("?profile=about")), "?profile=about");
  assert.equal(parseRoute("?profile=preferences").profile, "preferences");
  assert.equal(parseRoute("?profile=billing").profile, "account");
  assert.equal(applyPatch(profile, { screen: "profile", profile: "visited" }).profile, "visited");
  assert.equal(applyPatch(settings, { screen: "home" }).profile, "account");
  assert.equal(applyPatch(profile, { screen: "home" }).screen, "home");
  const opened = applyPatch(profile, { city: "austinfood", place: "franklin" });
  assert.equal(opened.screen, "city");
  assert.equal(opened.place, "franklin");
});

test("a question and the reader's own list each end the other", () => {
  const listed = applyPatch(nyc, { mine: "been" });
  assert.equal(applyPatch(listed, { ask: "where for dumplings" }).mine, "");
  assert.equal(applyPatch({ ...nyc, ask: "where for dumplings" }, { mine: "want" }).ask, "");
  assert.equal(parseRoute("?subreddit=FoodNYC&mine=been&ask=dumplings").mine, "");
  // Leaving out where they have been is a filter, and a question keeps it.
  assert.equal(applyPatch(applyPatch(nyc, { mine: "hide" }), { ask: "where for dumplings" }).mine, "hide");
});

test("a visit's day in a list drops the year when it is this one", () => {
  assert.equal(dayShort("2026-11-02", 2026), "Nov 2");
  assert.equal(dayShort("2025-11-02", 2026), "Nov 2, 2025");
  assert.equal(dayShort(null, 2026), null);
  assert.equal(dayShort("yesterday", 2026), null);
});

test("a visit from the rating dialog has its day, with its note trimmed, and later changes keep the note", () => {
  const said = { ...NO_RATINGS, overall: 1, taste: 2 };
  assert.deepEqual(withVisit(said, "  Get the pastrami.  ", "2026-12-20"), { status: "been", visited_on: "2026-12-20", ratings: said, note: "Get the pastrami." });
  assert.equal(withVisit(said, "   ", "2026-12-20").note, null);
  assert.equal(withVisit(said, "x".repeat(600), "2026-12-20").note?.length, 500);
  // A rating or a status touched afterwards is a whole new save, so it carries the note along.
  const p = place({ note: "Get the pastrami." });
  assert.equal(withStatus(p, "been", "2026-12-21").note, "Get the pastrami.");
  assert.equal(withStatus(p, "want", "2026-12-21").note, null);
  assert.equal(keptAs([p], "cellos", asKept(p), p)[0].note, "Get the pastrami.");
});

test("a visit says more when it has a lesser rating or a note", () => {
  assert.equal(saysMore(place({})), false);
  assert.equal(saysMore(place({ note: "Get the pastrami." })), true);
  assert.equal(saysMore(place({ ratings: { ...NO_RATINGS, wait: -2 } })), true);
});

test("a change that is refused is left out, and the others stand", () => {
  const held = [place({}), place({ entity_key: "katzs", name: "Katz's" })];
  const gone = { key: "cellos", body: null, base: null };
  const wished = { key: "raku", body: withStatus(null, "want", "2026-12-07"), base: { name: "Raku", cuisine: "Japanese", location: null, pct: 100 } };
  assert.deepEqual(withChanges(held, [gone, wished]).map((p) => p.entity_key), ["raku", "katzs"]);
  assert.deepEqual(withChanges(held, [wished]).map((p) => p.entity_key), ["raku", "cellos", "katzs"]);
  assert.equal(withChanges(held, []), held);
});

test("the profile's rows go in the order asked for, with what is not known last both ways", () => {
  const la = { name: "Los Angeles" }, ny = { name: "New York City" };
  const rows = [
    { ...place({ entity_key: "a", name: "Cellos", pct: 84, visited_on: "2026-11-02" }), city: ny },
    { ...place({ entity_key: "b", name: "Alma", pct: null, visited_on: null, created_at: "2026-11-05T00:00:00Z" }), city: la },
    { ...place({ entity_key: "c", name: "Birria", pct: 91, visited_on: "2026-12-01" }), city: la },
  ];
  const order = (...a: [Parameters<typeof inOrder>[1], boolean]) => inOrder(rows, ...a).map((p) => p.entity_key).join("");
  assert.deepEqual([order("name", false), order("name", true)], ["bca", "acb"]);
  assert.deepEqual([order("pct", true), order("pct", false)], ["cab", "acb"]);
  assert.deepEqual([order("day", true), order("day", false)], ["cab", "acb"]);
  // One city's rows are the newest first, whichever way the cities go.
  assert.deepEqual([order("city", false), order("city", true)], ["bca", "abc"]);
});

test("a wish shows the day it was made and a visit the day of it", () => {
  assert.equal(keptDay(place({})), "2026-11-02");
  assert.equal(keptDay(place({ status: "want", visited_on: null, created_at: new Date(2026, 10, 1, 12).toISOString() })), "2026-11-01");
});
