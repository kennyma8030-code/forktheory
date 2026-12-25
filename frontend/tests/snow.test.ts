// How much snow falls, and when it lets up. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { LEVELS, flakesFor, frameWatch } from "../src/lib/snow.ts";

test("a bigger window gets more snow, up to a most", () => {
  assert.ok(flakesFor(390, 844) < flakesFor(1440, 900));
  assert.equal(flakesFor(3840, 2160), flakesFor(9999, 9999));
});

test("each step down is cheaper than the last, and still snow", () => {
  for (let i = 1; i < LEVELS.length; i++) assert.ok(LEVELS[i].share < LEVELS[i - 1].share && LEVELS[i].sharp <= LEVELS[i - 1].sharp);
  assert.ok(LEVELS[LEVELS.length - 1].share > 0);
});

const ran = (gaps: number[]) => { const heavy = frameWatch(); return gaps.filter((g) => heavy(g)).length; };
test("the snow thins for frames that keep coming late, not for one slow moment or a page come back to", () => {
  assert.equal(ran(Array(900).fill(16.7)), 0);
  assert.equal(ran(Array(180).fill(34)), 2);
  assert.equal(ran([...Array(80).fill(16.7), ...Array(12).fill(60), ...Array(180).fill(16.7)]), 0);
  assert.equal(ran(Array(300).fill(4000)), 0);
});
