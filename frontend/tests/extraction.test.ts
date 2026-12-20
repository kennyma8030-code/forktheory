// Which fields of an extracted mention the dev view lists. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { FIELDS, isLevelSort, isSet, levelText, shownFields } from "../src/lib/extraction.ts";
import type { ExtractionFields } from "../src/api/types.ts";

const empty: ExtractionFields = {
  kind: "restaurant", named_in: "comment", location: null, experience: "none", opinion: "none",
  overall_level: null, taste_level: null, value_level: null, service_level: null, atmosphere_level: null,
  wait_level: null, avoid: false, dish_opinions: [], notes: [], tags: [], price_level: null,
  timeframe: "current", trend: null, status: null, is_chain: false,
};

test("a mention that says nothing lists nothing until the whole schema is asked for", () => {
  assert.deepEqual(shownFields(empty, false), []);
  assert.equal(shownFields(empty, true).length, FIELDS.length);
});

test("only the fields that say something are listed, in the schema's order", () => {
  const m = { ...empty, overall_level: 2, wait_level: -1, opinion: "stated", tags: ["sichuan"], status: "closed" };
  assert.deepEqual(shownFields(m, false).map((f) => f.label), ["overall", "wait", "opinion", "tags", "status"]);
});

test("a middling verdict is a verdict, and false is only a default where the schema requires the field", () => {
  assert.equal(isSet("overall_level", 0), true);
  assert.equal(isSet("price_level", 0), true);
  assert.equal(isSet("avoid", false), false);
  assert.equal(isSet("avoid", true), true);
  assert.equal(isSet("kind", "bar"), true);
  assert.equal(isSet("dish_opinions", []), false);
});

test("every field of the schema is listed once", () => {
  assert.deepEqual(FIELDS.map((f) => f.key).sort(), Object.keys(empty).sort());
});

test("a level reads as its number and the extractor's word", () => {
  assert.equal(levelText(2), "+2 superlative_praise");
  assert.equal(levelText(-1), "−1 knock");
  assert.equal(levelText(0), "0 mixed");
  assert.equal(levelText(-2, "price"), "−2 very_cheap");
  assert.equal(levelText(7), "+7");
});

test("only the extraction's levels are level sorts", () => {
  assert.equal(isLevelSort("taste"), true);
  assert.equal(isLevelSort("score"), false);
});
