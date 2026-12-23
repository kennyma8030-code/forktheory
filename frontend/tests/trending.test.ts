// What the Trending page says of a rise and of a comment's age, and which
// places it pins. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { FeedItem, LedgerItem, Rating } from "../src/api/types.ts";
import { agoWords, barsOf, riseOf, riseTip, risingPins, saidPins, withOlder } from "../src/lib/trending.ts";

test("a rise is a percent only where there was enough talk before to take one of", () => {
  assert.equal(riseOf({ current: 89, previous: 13 }), "585%");
  assert.equal(riseOf({ current: 63, previous: 5 }), "1,160%");
  // From nothing there is no percent, and from two it would be 3,250%.
  assert.equal(riseOf({ current: 74, previous: 0 }), "+74");
  assert.equal(riseOf({ current: 67, previous: 2 }), "+65");
});

test("a rise's tip gives the two numbers behind it", () => {
  assert.equal(riseTip({ current: 74, previous: 0 }, 30), "74 mentions in 30 days, none in the 30 before");
  assert.equal(riseTip({ current: 1200, previous: 13 }, 30), "1,200 mentions in 30 days, 13 in the 30 before");
});

test("the bars hold every day once, the period before first, against the tallest", () => {
  const before = Array.from({ length: 30 }, () => 0), now = [...before];
  before[29] = 5;
  now[0] = 4;
  now[4] = 6;
  now[29] = 1;
  const bars = barsOf({ previous_series: before, series: now });
  assert.equal(bars.length, 12);
  assert.deepEqual(bars.map((b) => b.now), [...Array(6).fill(false), ...Array(6).fill(true)]);
  // The first five days of the period share a bar, the tallest; empty ones keep a stub.
  assert.deepEqual(bars.map((b) => b.h), [6, 6, 6, 6, 6, 50, 100, 6, 6, 6, 6, 10]);
});

test("a period that does not cut evenly loses no day, and one with no talk is all stubs", () => {
  const ones = Array.from({ length: 53 }, () => 1);
  const bars = barsOf({ previous_series: Array(53).fill(0), series: ones });
  assert.ok(bars.slice(6).every((b) => b.h >= 88), "each holds 8 or 9 of the days");
  assert.ok(barsOf({ previous_series: [], series: [] }).every((b) => b.h === 6));
});

test("how long ago is said in words, and past a month as the date", () => {
  const now = Date.parse("2026-12-22T21:00:00Z");
  assert.equal(agoWords("2026-12-17T15:27:45Z", now), "5 days ago");
  assert.equal(agoWords("2026-12-21T20:00:00Z", now), "1 day ago");
  assert.equal(agoWords("2026-12-22T20:00:00Z", now), "1 hour ago");
  assert.equal(agoWords("2026-12-22T20:48:00Z", now), "12 minutes ago");
  assert.equal(agoWords("2026-12-22T20:59:40Z", now), "just now");
  assert.equal(agoWords("2026-12-22T21:00:05Z", now), "just now", "a clock a little behind the server's");
  assert.match(agoWords("2026-11-04T12:00:00Z", now), /^Nov \d$/);
  assert.equal(agoWords("nonsense", now), "");
});

const spot = (lat: number) => ({ lat, lng: -74, address: null, borough: null });
const said = (id: string, places: FeedItem["places"]) => ({ id, places }) as FeedItem;

test("an older page goes under the comments, and none is listed twice", () => {
  const got = withOlder([said("a", []), said("b", [])], [said("b", []), said("c", [])]);
  assert.deepEqual(got.map((i) => i.id), ["a", "b", "c"]);
});

test("each place the comments name is pinned once, where it is known to be", () => {
  const attaboy = { key: "attaboy", name: "Attaboy", cuisine: "Bar", pct: 81, location: spot(40.7) };
  const pins = saidPins([
    said("a", [attaboy, { key: "bong", name: "Bong", location: null }]),
    said("b", [attaboy, { key: "dagon", name: "Dagon", location: spot(40.8) }, { key: "old", name: "Old API" }]),
  ]);
  assert.deepEqual(pins, [
    { key: "attaboy", name: "Attaboy", lat: 40.7, lng: -74, pct: 81, cuisine: "Bar" },
    { key: "dagon", name: "Dagon", lat: 40.8, lng: -74, pct: null, cuisine: null },
  ]);
});

test("a rising place is pinned with its score, or without one where too few have said", () => {
  const item = (key: string, over: Partial<LedgerItem>) => ({ entity_key: key, name: key, cuisine: null, location: spot(40.7), rating: null, ...over }) as LedgerItem;
  const pins = risingPins([
    item("raku", { rating: { pos: 80, neg: 20, pct_pos: 0.8, rankable: true } as Rating }),
    item("caotang", { location: null }),
    item("ia", {}),
  ]);
  assert.deepEqual(pins.map((p) => [p.key, p.pct]), [["raku", 80], ["ia", null]]);
});
