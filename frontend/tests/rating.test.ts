// The wording of a rating, without a browser. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { isRankable, outOfTen, quality } from "../src/lib/rating.ts";
import type { Rating } from "../src/api/types.ts";

const rating: Rating = {
  window_days: 365, pos: 178, neg: 34, neutral: 10, endorse: 162, superlative: 40, recommenders: 340,
  pct_pos: 0.8396, lb: 0.8, neg_share: 0.25, rankable: true, busy: true, badge: "consensus", last_voice: null,
  categories: {},
};

test("not rankable means no score", () => {
  assert.equal(isRankable(null), false);
  assert.equal(isRankable({ ...rating, rankable: false }), false);
  assert.equal(isRankable(rating), true);
});

test("a score is out of ten with one decimal, and a perfect one is a plain 10", () => {
  assert.deepEqual([0, 9, 70, 74, 99, 100].map(outOfTen), ["0.0", "0.9", "7.0", "7.4", "9.9", "10.0"]);
});

test("a score's colour is asked for by its whole percent, held to the scale", () => {
  assert.deepEqual([-3, 73.6, 140].map((p) => quality(p)["--q"]), [0, 74, 100]);
});
