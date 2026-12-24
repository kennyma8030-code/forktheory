// What goes on the landing page's wall, what a card says, which score a row
// shows, and where the map frames a list. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { CategoryRating, FeedItem, LedgerItem, Rating } from "../src/api/types.ts";
import { cityView, pinBounds } from "../src/lib/cities.ts";
import { SORTS, WHOLE_SORTS, shareOf, sortOf } from "../src/lib/sorts.ts";
import { SORT_IDS } from "../src/state/route.ts";
import { quoteLine, wallColumns, wallPlaces, wallPool, wallQuotes, placeStat, type WallCard } from "../src/lib/wall.ts";

const rating = { pos: 53, neg: 0, pct_pos: 1, rankable: true } as Rating;
const item = (over: Partial<LedgerItem>) => ({ entity_key: "raku", name: "Raku", current: 12, previous: 1, rating, ...over }) as LedgerItem;

const comment = (over: Partial<FeedItem>): FeedItem => ({
  kind: "comment", id: "t1_a", cursor: "c", author: "a", score: 1, created_utc: "2026-11-01T00:00:00Z",
  body: "Best pastrami I have ever had, worth the line.", permalink: "/r/FoodNYC/x", was_deleted_later: false,
  title: null, num_comments: null, places: [{ key: "katzs", name: "Katz's" }], ...over,
});

test("a row's score is the percent who were positive, of the place or of one thing", () => {
  const taste = { pos: 9, neg: 1, neutral: 0, pct_pos: 0.896, lb: 0.6, rankable: true } as CategoryRating;
  const rated = item({ rating: { ...rating, pct_pos: 0.836, categories: { taste, wait: { ...taste, rankable: false } } } as Rating });
  assert.equal(shareOf(rated), 84);
  assert.equal(shareOf(rated, "taste"), 90);
  // Under the minimum number of people there is none, whichever it is of.
  assert.equal(shareOf(rated, "wait"), null);
  assert.equal(shareOf(rated, "value"), null, "nobody spoke of it");
  assert.equal(shareOf(item({ rating: { pos: 3, neg: 0, pct_pos: 1, rankable: false } as Rating })), null);
  assert.equal(shareOf(item({ rating: null })), null);
});

test("a place rated for one thing only has that score and no overall one", () => {
  const wait = { pos: 2, neg: 8, neutral: 0, pct_pos: 0.2, lb: 0.1, rankable: true } as CategoryRating;
  const only = item({ rating: { pos: 0, neg: 0, pct_pos: null, rankable: false, categories: { wait } } as unknown as Rating });
  assert.equal(shareOf(only), null);
  assert.equal(shareOf(only, "wait"), 20);
});

test("every sort a link can name has its ranking, the whole place's first and then one thing's each", () => {
  assert.deepEqual(SORTS.map((s) => s.id), SORT_IDS);
  assert.ok(SORTS.slice(0, WHOLE_SORTS).every((s) => s.of === "overall"));
  assert.deepEqual(SORTS.slice(WHOLE_SORTS).map((s) => s.of), ["taste", "value", "service", "atmosphere", "wait"]);
  // Each of those is the board of the same name, and only talked has none.
  assert.ok(SORTS.slice(WHOLE_SORTS).every((s) => s.board === s.of));
  assert.deepEqual(SORTS.filter((s) => s.board === null).map((s) => s.id), ["talked"]);
  assert.equal(sortOf("gems").full, "Hidden gem");
});

test("a card says how it scores and who said so", () => {
  assert.equal(placeStat("loved", item({})), "10.0 out of 10, 53 people");
  assert.equal(placeStat("talked", item({ current: 1516 })), "1,516 mentions");
  assert.equal(placeStat("loved", item({ rating: null })), "");
  // Too few people for a score.
  assert.equal(placeStat("loved", item({ rating: { pos: 3, neg: 0, pct_pos: 1, rankable: false } as Rating })), "");
});

test("only a comment that reads as one line becomes a card", () => {
  assert.equal(quoteLine("  Get the udon.\n\nTrust me on this one.  "), "Get the udon. Trust me on this one.");
  assert.equal(quoteLine("ok"), null);
  assert.equal(quoteLine("see https://example.com/menu for the full list of dishes"), null);
  const long = `${"The noodles were springy and the broth was deep. ".repeat(2)}${"x".repeat(200)}.`;
  assert.equal(quoteLine(long), "The noodles were springy and the broth was deep. The noodles were springy and the broth was deep.");
  assert.equal(quoteLine("x".repeat(300)), null);
});

test("the wall leaves out deleted comments, posts and comments about no place", () => {
  const cards = wallQuotes([
    comment({ id: "1", score: 2 }),
    comment({ id: "2", body: "Honestly overhyped, the bread falls apart.", score: 9 }),
    comment({ id: "3", body: "This one was deleted after we read it.", was_deleted_later: true }),
    comment({ id: "4", body: "A post, which names no restaurant at all.", kind: "post" }),
    comment({ id: "5", body: "A comment that mentions nowhere in particular.", places: [] }),
  ], "FoodNYC");
  assert.deepEqual(cards.map((c) => c.text), [
    "Honestly overhyped, the bread falls apart.", "Best pastrami I have ever had, worth the line.",
  ]);
  assert.equal(cards[0].kind === "quote" && cards[0].sub, "r/FoodNYC on Katz's");
});

test("one place gets two cards at most, its best liked, and none that swears", () => {
  const bodies = ["The first thing said about it here.", "The second thing said about it here.", "The third thing said about it here.", "The service there was a shit show."];
  const cards = wallQuotes(bodies.map((body, i) => comment({ id: String(i), body, score: i })), "FoodNYC");
  assert.deepEqual(cards.map((c) => c.text), [bodies[2], bodies[1]]);
});

test("comments and places alternate, and the rankings take turns", () => {
  const q = (text: string): WallCard => ({ kind: "quote", text, sub: "" });
  const loved = wallPlaces("loved", [item({}), item({ name: "Jua" })]);
  const talked = wallPlaces("talked", [item({ name: "Katz's" })]);
  const pool = wallPool([q("a"), q("b"), q("c"), q("d")], [loved, talked]);
  assert.deepEqual(pool.map((c) => c.text), ["a", "Raku", "b", "Katz's", "c", "Jua", "d"]);
  assert.equal(loved[0].kind === "place" && loved[0].label, "Highest rated");
});

test("columns loop without a jump and do not move in step", () => {
  const pool = Array.from({ length: 20 }, (_, i): WallCard => ({ kind: "quote", text: String(i), sub: "" }));
  const cols = wallColumns(pool, 4, 7, 95, 11);
  assert.equal(cols.length, 4);
  for (const c of cols) {
    assert.equal(c.cards.length, 14);
    assert.deepEqual(c.cards.slice(0, 7), c.cards.slice(7));
    assert.ok(c.delay <= 0 && -c.delay < c.duration);
  }
  assert.notEqual(cols[0].cards[0], cols[1].cards[0]);
  assert.equal(new Set(cols.map((c) => c.duration)).size, 4);
  assert.deepEqual(wallColumns([], 4, 7, 95, 11), []);
});

test("the map frames the body of a list, not its outliers", () => {
  assert.equal(pinBounds([]), null);
  assert.equal(pinBounds([{ lat: 40.7, lng: -74 }]), null);
  assert.deepEqual(pinBounds([{ lat: 40.7, lng: -74 }, { lat: 40.8, lng: -73.9 }]), [[-74, 40.7], [-73.9, 40.8]]);
  // Twenty pins in Manhattan and one far south-west: the far one is left out of the frame.
  const many = Array.from({ length: 20 }, (_, i) => ({ lat: 40.7 + i * 0.005, lng: -74 + i * 0.002 }));
  const [[west, south]] = pinBounds([...many, { lat: 40.5, lng: -74.25 }])!;
  assert.ok(south >= 40.7 && west >= -74);
  // A search's answer is framed whole: the far one is in it.
  assert.deepEqual(pinBounds([...many, { lat: 40.5, lng: -74.25 }], true)![0], [-74.25, 40.5]);
});

test("an unknown city opens on the continent, not on another city", () => {
  assert.deepEqual(cityView("FoodNYC").center, [-73.972, 40.737]);
  assert.ok(cityView("somewhere").zoom < 5);
});
