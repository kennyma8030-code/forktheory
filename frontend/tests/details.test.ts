import assert from "node:assert/strict";
import { test } from "node:test";
import type { Looked, Researched, Week } from "../src/api/types.ts";
import { dayLines, priceWord, sameAllWeek, sameDoor, sources, todayIn, webLink } from "../src/lib/details.ts";

const every = (ranges: string[]): Week => ({ mon: ranges, tue: ranges, wed: ranges, thu: ranges, fri: ranges, sat: ranges, sun: ranges });

test("hours read as people say them, past midnight too", () => {
  assert.deepEqual(dayLines(["11:00-15:30", "17:00-24:00"]), ["11 AM to 3:30 PM", "5 PM to 12 AM"]);
  assert.deepEqual(dayLines(["12:00-02:00"]), ["12 PM to 2 AM"]);
  assert.deepEqual(dayLines(["00:00-24:00"]), ["Open 24 hours"]);
  assert.deepEqual(dayLines([]), ["Closed"]);
});

test("a week is one line only when every day is alike", () => {
  assert.ok(sameAllWeek(every(["11:00-22:00"])));
  assert.ok(!sameAllWeek({ ...every(["11:00-22:00"]), sun: [] }));
});

test("today is the city's day, not the reader's", () => {
  const at = new Date("2026-12-26T06:30:00Z");
  assert.equal(todayIn("FoodNYC", at), "sat");
  assert.equal(todayIn("FoodLosAngeles", at), "fri");
  assert.match(todayIn("somewhere new", at), /^(fri|sat)$/);
});

test("only a plain web link is given to a reader", () => {
  assert.deepEqual(webLink("https://www.diner.example/menu"), { href: "https://www.diner.example/menu", host: "diner.example" });
  for (const bad of ["javascript:alert(1)", "ftp://diner.example", "https://known.com@other.com", "diner.example", ""]) assert.equal(webLink(bad), null, bad);
});

test("a price tier has a word, and anything else none", () => {
  assert.deepEqual(["$", "$$$$", "$$$$$", "cheap"].map(priceWord), ["Inexpensive", "Very expensive", null, null]);
});

test("details read on two days say each its own", () => {
  const looked = <T>(value: T, source_url: string, checked_at: string): Looked<T> => ({ value, source_url, checked_at, branch_address: null });
  const found: Researched = {
    website: looked("https://diner.example/", "https://diner.example/", "2026-12-23T12:00:00Z"),
    hours: looked(every([]), "https://diner.example/visit", "2026-12-23T12:00:00Z"),
    phone: looked("212-555-0123", "javascript:alert(1)", "2026-12-23T12:00:00Z"),
    price_tier: looked("$$", "https://diner.example/menu", "2026-12-25T12:00:00Z"),
    dishes: looked(["Pie"], "https://diner.example/menu", "2026-12-25T12:00:00Z"),
  };
  assert.deepEqual(sources(found, false).map(({ day, of }) => [day, of.map((o) => o.what)]), [["Dec 23, 2026", ["hours"]], ["Dec 25, 2026", ["price"]]]);
  assert.deepEqual(sources(found, true)[1].of.map((o) => o.what), ["price", "menu"]);
});

test("one door is told by its number", () => {
  assert.ok(sameDoor("943 1 AVENUE", "943 1st Ave, Manhattan"));
  assert.ok(!sameDoor("943 1 AVENUE", "94 1 AVENUE, Manhattan"));
  assert.ok(!sameDoor("Pier 57", "Pier 57"));
});
