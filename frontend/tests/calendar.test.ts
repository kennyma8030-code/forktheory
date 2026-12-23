// The date picker's days, without a browser. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { dayAfter, monthAfter, monthDays, monthOf, sameDay } from "../src/lib/calendar.ts";

test("a month's cells start on the weekday it starts on", () => {
  const december = monthDays("2026-12"); // the 1st is a Tuesday
  assert.deepEqual(december.slice(0, 4), [null, null, "2026-12-01", "2026-12-02"]);
  assert.equal(december.at(-1), "2026-12-31");
  assert.equal(monthDays("2024-02").filter(Boolean).length, 29);
  assert.equal(monthDays("2026-02")[0], "2026-02-01");
});

test("days and months run over the ends of their year", () => {
  assert.equal(dayAfter("2026-12-31", 1), "2027-01-01");
  assert.equal(dayAfter("2026-03-01", -1), "2026-02-28");
  assert.equal(dayAfter("2026-11-02", 7), "2026-11-09");
  assert.deepEqual([monthAfter("2026-01", -1), monthAfter("2026-12", 1)], ["2025-12", "2027-01"]);
  assert.equal(monthOf("2026-11-02"), "2026-11");
});

test("the same day of a shorter month is its last", () => {
  assert.equal(sameDay("2026-03-31", -1), "2026-02-28");
  assert.equal(sameDay("2026-11-02", 1), "2026-12-02");
});
