// The rules for a reader's own places, without a browser. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { NO_RATINGS, dayShort, dayWords, hiddenKeys, isoDay, keptAs, keptLine, levelDots, levelLabel, monthWords, pctDots, withRating, withStatus, withVisit } from "../src/lib/mine.ts";
import { HOME_ROUTE, applyPatch, formatRoute, parseRoute, type Route } from "../src/state/route.ts";
import type { MyPlace } from "../src/api/types.ts";

const place = (over: Partial<MyPlace>): MyPlace => ({
  entity_key: "cellos", name: "Cellos", cuisine: "Pizza", location: null, pct: 84, on_board: true,
  status: "been", visited_on: "2026-11-02", ratings: { ...NO_RATINGS, overall: 2 }, note: null,
  created_at: "2026-11-01T00:00:00Z", updated_at: "2026-11-03T00:00:00Z", ...over,
});
const nyc: Route = { ...HOME_ROUTE, screen: "city" };

test("a level has a word, and no level has none", () => {
  assert.deepEqual([-2, 0, 2].map(levelLabel), ["Bad", "Fine", "Great"]);
  assert.equal(levelLabel(null), null);
});

test("a day is the reader's calendar day, read back without a time zone", () => {
  assert.equal(isoDay(new Date(2026, 10, 2, 23, 30)), "2026-11-02");
  assert.equal(dayWords("2026-11-02"), "2 Nov 2026");
  assert.equal(dayWords(null), null);
  assert.equal(dayWords("yesterday"), null);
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

test("a rating is set by choosing a level and taken off by choosing it again", () => {
  const p = place({});
  assert.equal(withRating(p, "taste", 1).ratings.taste, 1);
  assert.equal(withRating(p, "overall", 2).ratings.overall, null);
  assert.equal(withRating(p, "overall", -1).ratings.overall, -1);
  // The visit is not the rating's to change.
  assert.equal(withRating(p, "taste", 1).visited_on, "2026-11-02");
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

test("a kept place says what it is kept as, and when", () => {
  assert.equal(keptLine(place({})), "Been 2 Nov 2026");
  assert.equal(keptLine(place({ visited_on: null })), "Been");
  assert.equal(keptLine(place({ status: "want", visited_on: null })), "Want to go");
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
  assert.deepEqual([2, 1, 0, -1, -2].map((l) => levelDots(l)?.n), [5, 4, 3, 2, 1]);
  assert.deepEqual([2, 1, 0, -1, -2].map((l) => levelDots(l)?.tone), ["great", "good", "fine", "poor", "bad"]);
  assert.equal(levelDots(null), null);
  assert.deepEqual([96, 90, 89, 75, 74, 60, 59, 45, 44, 0].map((p) => pctDots(p)?.n), [5, 5, 4, 4, 3, 3, 2, 2, 1, 1]);
  assert.equal(pctDots(null), null);
});

test("an account dates from a month", () => {
  assert.equal(monthWords(new Date(2026, 11, 7, 12).toISOString()), "Dec 2026");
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
});

test("a visit from the rating dialog is today's, with its note trimmed, and later changes keep the note", () => {
  const said = { ...NO_RATINGS, overall: 1, taste: 2 };
  assert.deepEqual(withVisit(said, "  Get the pastrami.  ", "2026-12-20"), { status: "been", visited_on: "2026-12-20", ratings: said, note: "Get the pastrami." });
  assert.equal(withVisit(said, "   ", "2026-12-20").note, null);
  assert.equal(withVisit(said, "x".repeat(600), "2026-12-20").note?.length, 500);
  // A rating or a status touched afterwards is a whole new save, so it carries the note along.
  const p = place({ note: "Get the pastrami." });
  assert.equal(withRating(p, "value", 0).note, "Get the pastrami.");
  assert.equal(withStatus(p, "been", "2026-12-21").note, "Get the pastrami.");
  assert.equal(withStatus(p, "want", "2026-12-21").note, null);
  assert.equal(keptAs([p], "cellos", withRating(p, "value", 0), p)[0].note, "Get the pastrami.");
});
